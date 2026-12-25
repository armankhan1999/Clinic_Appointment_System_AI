"""Retention runs: the DPO's dry run, enabling a rule, and the nightly `retention.apply` job (E02-S05-T02;
E02-S05-AC1 to AC6; data LLD 5.2, backend LLD 7.3 and 8.5).

- Dry run (AC1). Counts, per saved rule, the records past its period that are not held, the oldest of them and
  the held records per hold id, through revision 0055's retention_preview. It deletes nothing; a rule in
  `draft` moves to `dry_run_done`, and every rule's version rises so an enable sent against the counts the DPO
  saw before is refused with 412.
- Enabling (AC1). Only a rule whose current period had a dry run in the last 7 days (Proposed, data LLD 5.2)
  and whose category the job applies (APPLIED_CATEGORIES); a fresh sign-in, If-Match, audit.
- The job (AC2 to AC6). Daily per tenant as the maintenance role, in that tenant's unit of work only (AC6).
  Each batch of at most 5,000 records is its own transaction together with the run report's counts and
  cursor, so a run cut short at any point resumes from its cursor without deleting twice or skipping (AC5).
  Held records are never selected and the report lists them per hold id (AC3); the log floor is applied in the
  database whatever the rule says (AC4). The job's unit of work lives under the 90 s transaction timeout, so a
  run stops after RUN_BUDGET and the next night continues from its cursor. A failed run is marked `failed`,
  counted for the alarm (E02-S05-T03) and raised, so the queue retries it and `platform.job_runs` records it.
- Audit: `retention.dry_run`, `retention.rule_enabled` / `retention.rule_disabled` and `retention.run`, with
  categories and counts only.
"""

import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import UUID, uuid7

import structlog
from opentelemetry import metrics
from sqlalchemy import BigInteger, DateTime, Integer, Text, column, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.compliance.app.retention_policies import policies_version
from clinic.compliance.domain.privacy import APPLIED_CATEGORIES, RetentionDryRunRequired, RetentionNotApplied
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.compliance.infra.models import RetentionPolicy, RetentionRun
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.payments.app.common import require_fresh_sign_in
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import NotFound, PreconditionFailed
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

JOB_NAME: Final = "retention.apply"
BATCH: Final = 5_000  # E02-S05-AC2; revision 0055 refuses more
RUN_BUDGET: Final = timedelta(seconds=45)  # the job's unit of work ends at 90 s (tenant_context.py)
DRY_RUN_FRESH: Final = timedelta(days=7)
RUNS_SHOWN: Final = 20

_failed = metrics.get_meter(__name__).create_counter(
    "retention_runs_failed_total", description="Nightly retention runs that failed (E02-S05-AC5 alarm)"
)
_applied = metrics.get_meter(__name__).create_counter(
    "retention_records_total", description="Records deleted or purged by the nightly retention runs"
)


@dataclass(frozen=True, slots=True)
class CategoryCount:
    data_category: str
    period_days: int
    due: int
    oldest: datetime | None
    held: Mapping[str, int]  # hold id -> held records past the period
    applied: bool


@dataclass(frozen=True, slots=True)
class DryRunView:
    run_id: UUID
    ran_at: datetime
    categories: tuple[CategoryCount, ...]
    version: int  # the retention policies' new ETag


@dataclass(frozen=True, slots=True)
class RunView:
    id: UUID
    kind: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    counts: Mapping[str, Any]
    held: Mapping[str, Any]
    error_code: str | None
    more_remaining: bool


def _schema(session: AsyncSession) -> str:
    """The tenant schema the session's engine maps tables to; a function call needs it spelled out."""
    return str(session.get_bind().get_execution_options()["schema_translate_map"][None])


async def preview(
    session: AsyncSession, category: str, period_days: int
) -> tuple[int, datetime | None, dict[str, int]]:
    """Revision 0055's dry run of one category for the session's tenant: due, oldest due, held per hold id."""
    found = (
        getattr(func, _schema(session))
        .retention_preview(literal(category, Text()), literal(period_days, Integer()))
        .table_valued(
            column("due", BigInteger()), column("oldest", DateTime(timezone=True)), column("held", JSONB())
        )
    )
    row = (await session.execute(select(found.c.due, found.c.oldest, found.c.held))).one()
    return int(row.due), row.oldest, {str(key): int(value) for key, value in row.held.items()}


async def _batch(
    session: AsyncSession, category: str, period_days: int, after_at: datetime | None, after_key: str | None
) -> tuple[int, datetime | None, str | None]:
    done = (
        getattr(func, _schema(session))
        .retention_batch(
            literal(category, Text()),
            literal(period_days, Integer()),
            literal(after_at, DateTime(timezone=True)),
            literal(after_key, Text()),
            literal(BATCH, Integer()),
        )
        .table_valued(
            column("affected", BigInteger()),
            column("last_at", DateTime(timezone=True)),
            column("last_key", Text()),
        )
    )
    row = (await session.execute(select(done.c.affected, done.c.last_at, done.c.last_key))).one()
    return int(row.affected), row.last_at, row.last_key


class RetentionRuns:
    def __init__(self, sessions: SessionSource, audit: AuditWriter, *, step_up_max_age: timedelta) -> None:
        self._sessions = sessions
        self._audit = audit
        self._step_up_max_age = step_up_max_age

    async def dry_run(self, principal: StaffPrincipal, origin: Origin) -> DryRunView:
        principal.access.authorize(Permission.RETENTION_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            rows = await _rules(uow, lock=True)
            now: datetime = (await uow.session.execute(select(func.now()))).scalar_one()
            counts: list[CategoryCount] = []
            for row in rows.values():
                due, oldest, held = await preview(uow.session, row.data_category, row.period_days)
                counts.append(
                    CategoryCount(
                        row.data_category, row.period_days, due, oldest, held,
                        row.data_category in APPLIED_CATEGORIES,
                    )
                )  # fmt: skip
            run = RetentionRun(
                id=uuid7(),
                kind="dry_run",
                status="completed",
                finished_at=now,
                counts_doc={c.data_category: _count_doc(c) for c in counts},
                held_doc={c.data_category: dict(c.held) for c in counts if c.held},
            )
            uow.session.add(run)
            for count in counts:
                row = rows[count.data_category]
                row.dry_run_at = now
                row.dry_run_counts_doc = {
                    **_count_doc(count),
                    "run_id": str(run.id),
                    "held": dict(count.held),
                }
                if row.status == "draft":
                    row.status = "dry_run_done"
                row.version += 1
            await uow.session.flush()
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="retention.dry_run",
                    entity_type="retention_runs",
                    entity_id=str(run.id),
                    args={"due": {c.data_category: c.due for c in counts}},
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
            return DryRunView(run.id, now, tuple(counts), policies_version(rows.values()))

    async def set_enabled(
        self,
        principal: StaffPrincipal,
        category: str,
        enabled: bool,
        expected_version: int,
        origin: Origin,
    ) -> None:
        principal.access.authorize(Permission.RETENTION_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            await require_fresh_sign_in(
                uow, principal, self._step_up_max_age, "Please sign in again to change when data is deleted."
            )
            rows = await _rules(uow, lock=True)
            if policies_version(rows.values()) != expected_version:
                raise PreconditionFailed()
            row = rows.get(category)
            if row is None:
                raise NotFound("No retention rule is saved for that category.")
            before = row.status
            if enabled:
                if category not in APPLIED_CATEGORIES:
                    raise RetentionNotApplied(
                        "Records of this category are not deleted automatically yet; the rule can be dry run "
                        "but not enabled.",
                        data_category=category,
                    )
                now: datetime = (await uow.session.execute(select(func.now()))).scalar_one()
                if row.status == "draft" or row.dry_run_at is None or now - row.dry_run_at > DRY_RUN_FRESH:
                    raise RetentionDryRunRequired(
                        "Run a dry run of the current period first; it counts for 7 days.",
                        data_category=category,
                    )
                if row.status != "enabled":
                    row.status, row.enabled_by, row.enabled_at = "enabled", principal.user_id, now
            elif row.status == "enabled":
                row.status = "disabled"
            if row.status == before:
                return  # already so: nothing changes and nothing is audited
            row.version += 1
            await uow.session.flush()
            self._audit.write(
                uow.session,
                AuditEntry(
                    action="retention.rule_enabled" if enabled else "retention.rule_disabled",
                    entity_type="retention_policies",
                    entity_id=str(row.id),
                    before={"status": before},
                    after={"status": row.status, "period_days": row.period_days},
                    args={"data_category": category},
                    ip=origin.ip,
                    user_agent=origin.user_agent,
                ),
            )
        log.info("retention_rule_changed", data_category=category, enabled=enabled)

    async def runs(self, principal: StaffPrincipal) -> tuple[RunView, ...]:
        principal.access.authorize(Permission.RETENTION_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            found = await uow.session.scalars(
                select(RetentionRun)
                .order_by(RetentionRun.started_at.desc(), RetentionRun.id.desc())
                .limit(RUNS_SHOWN)
            )
            return tuple(_run_view(run) for run in found)


async def _rules(uow: UnitOfWork, *, lock: bool) -> dict[str, RetentionPolicy]:
    query = select(RetentionPolicy).order_by(RetentionPolicy.data_category)
    found = await uow.session.scalars(query.with_for_update() if lock else query)
    return {row.data_category: row for row in found}


def _count_doc(count: CategoryCount) -> dict[str, Any]:
    return {
        "period_days": count.period_days,
        "due": count.due,
        "oldest": count.oldest.isoformat() if count.oldest else None,
        "applied": count.applied,
    }


def _run_view(run: RetentionRun) -> RunView:
    return RunView(
        id=run.id,
        kind=run.kind,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        counts=run.counts_doc,
        held=run.held_doc,
        error_code=run.error_code,
        more_remaining=bool(run.cursor_doc),
    )


# The job's audit rows carry counts only, so no before or after image is ever hashed with this key.
_JOB_AUDIT: Final = SqlAuditWriter(secrets.token_bytes(32))


async def apply_retention(uow: UnitOfWork, now: datetime, *, budget: timedelta = RUN_BUDGET) -> int:
    """The job `retention.apply`: one tenant's enabled rules, batch by batch. Returns the records changed."""
    key = f"retention:{uow.context.tenant_id}"
    if not await uow.session.scalar(select(func.pg_try_advisory_xact_lock(func.hashtextextended(key, 0)))):
        return 0  # this tenant's run is going on elsewhere
    rules = [
        (row.data_category, row.period_days)
        for row in await uow.session.scalars(
            select(RetentionPolicy)
            .where(RetentionPolicy.status == "enabled", RetentionPolicy.data_category.in_(APPLIED_CATEGORIES))
            .order_by(RetentionPolicy.data_category)
        )
    ]
    if not rules:
        return 0
    run_id, cursor = await _start(uow)
    deadline = time.monotonic() + budget.total_seconds()
    total = 0
    try:
        for category, period_days in rules:
            place = cursor.get(category) or {}
            if place.get("done"):
                continue
            if time.monotonic() > deadline:
                await _finish(uow, run_id, total, more_remaining=True)
                return total
            if "held" not in place:
                async with uow.separate() as step:
                    _, _, held = await preview(step.session, category, period_days)
                    await _record(step, run_id, category, held=held)
            after_at = datetime.fromisoformat(place["after_at"]) if place.get("after_at") else None
            after_key = place.get("after_key")
            purged = 0
            while True:
                if time.monotonic() > deadline:
                    await _finish(uow, run_id, total, more_remaining=True)
                    return total
                async with uow.separate() as step:
                    if not await _rule_unchanged(step.session, category, period_days):
                        await _record(step, run_id, category, done=True)
                        log.warning(
                            "retention_rule_changed", run_id=str(run_id), category=category, records=purged
                        )
                        break
                    affected, last_at, last_key = await _batch(
                        step.session, category, period_days, after_at, after_key
                    )
                    done = affected < BATCH
                    await _record(
                        step, run_id, category, affected=affected, done=done,
                        after_at=last_at or after_at, after_key=last_key or after_key,
                    )  # fmt: skip
                total += affected
                purged += affected
                _applied.add(affected, {"category": category})
                after_at, after_key = last_at or after_at, last_key or after_key
                if done:
                    break
    except Exception as exc:
        _failed.add(1)
        log.error("retention_run_failed", run_id=str(run_id), error=type(exc).__name__, records=total)
        async with uow.separate() as record:
            run = await record.session.get(RetentionRun, run_id, with_for_update=True)
            if run is not None:
                run.status, run.error_code, run.version = "failed", type(exc).__name__[:100], run.version + 1
        raise
    await _finish(uow, run_id, total, more_remaining=False)
    return total


async def _rule_unchanged(session: AsyncSession, category: str, period_days: int) -> bool:
    """The rule as the run read it, still enabled with the same period. The row stays share-locked until the
    batch commits, so a DPO's disable or new period waits for the batch in flight and stops the rest."""
    rule = (
        await session.execute(
            select(RetentionPolicy.status, RetentionPolicy.period_days)
            .where(RetentionPolicy.data_category == category)
            .with_for_update(read=True)
        )
    ).first()
    return rule is not None and rule.status == "enabled" and rule.period_days == period_days


async def _start(uow: UnitOfWork) -> tuple[UUID, dict[str, Any]]:
    """A new run, taking over the cursor of the last run that did not finish (AC5)."""
    async with uow.separate() as step:
        unfinished = await step.session.scalar(
            select(RetentionRun)
            .where(RetentionRun.kind == "apply", RetentionRun.cursor_doc.is_not(None))
            .order_by(RetentionRun.started_at.desc())
            .limit(1)
            .with_for_update()
        )
        cursor: dict[str, Any] = dict(unfinished.cursor_doc or {}) if unfinished is not None else {}
        if unfinished is not None:
            unfinished.cursor_doc = None
            unfinished.version += 1
            if unfinished.status == "running":  # its worker died: it ends here
                unfinished.status, unfinished.error_code = "failed", "INTERRUPTED"
        # Categories finished last time start again tonight; unfinished ones go on from their cursor, and
        # every category's holds are listed again in tonight's report.
        cursor = {
            category: {name: value for name, value in place.items() if name != "held"}
            for category, place in cursor.items()
            if not place.get("done")
        }
        run = RetentionRun(
            id=uuid7(), kind="apply", status="running", counts_doc={}, held_doc={}, cursor_doc=cursor or None
        )
        step.session.add(run)
    return run.id, cursor


async def _record(
    step: UnitOfWork,
    run_id: UUID,
    category: str,
    *,
    held: Mapping[str, int] | None = None,
    affected: int = 0,
    done: bool = False,
    after_at: datetime | None = None,
    after_key: str | None = None,
) -> None:
    """The run report's counts and cursor, in the same transaction as the batch they describe."""
    run = await step.session.get(RetentionRun, run_id, with_for_update=True)
    if run is None:  # made by _start in a committed transaction of this run
        raise RuntimeError("the retention run row is missing")
    counts = dict(run.counts_doc)
    entry = dict(counts.get(category) or {"affected": 0})
    entry["affected"] = int(entry["affected"]) + affected
    counts[category] = entry
    cursor = dict(run.cursor_doc or {})
    place = dict(cursor.get(category) or {})
    if held is not None:
        run.held_doc = {**run.held_doc, category: dict(held)}
        place["held"] = True
    else:
        place.update(
            done=done,
            after_at=after_at.isoformat() if after_at else None,
            after_key=after_key,
        )
    cursor[category] = place
    run.counts_doc, run.cursor_doc = counts, cursor
    run.version += 1


async def _finish(uow: UnitOfWork, run_id: UUID, total: int, *, more_remaining: bool) -> None:
    async with uow.separate() as step:
        run = await step.session.get(RetentionRun, run_id, with_for_update=True)
        if run is None:
            raise RuntimeError("the retention run row is missing")
        run.status = "completed"
        run.finished_at = (await step.session.execute(select(func.now()))).scalar_one()
        if not more_remaining:
            run.cursor_doc = None
        run.version += 1
        held = {category: sum(per_hold.values()) for category, per_hold in run.held_doc.items()}
        _JOB_AUDIT.write(
            step.session,
            AuditEntry(
                action="retention.run",
                entity_type="retention_runs",
                entity_id=str(run_id),
                args={
                    "affected": {c: int(v.get("affected", 0)) for c, v in run.counts_doc.items()},
                    "held": held,
                    "more_remaining": more_remaining,
                },
            ),
        )
    log.info("retention_run_done", run_id=str(run_id), records=total, more_remaining=more_remaining)
