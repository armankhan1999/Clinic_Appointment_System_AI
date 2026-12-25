"""Retention periods per data category (E02-S01-T02, AC2; backend LLD 7.3 retention policies).

The DPO sets a period within its class's range of `platform.retention_classes` (p012); audit and security
logs keep at least 365 days. A period below the floor is refused with 422 RETENTION_BELOW_MINIMUM naming the
floor, and revision 0044 refuses the same in the database. A changed rule goes back to `draft`: it runs
only after a dry run and the DPO enabling it (data LLD 5.2, E02-S05).

The collection's ETag is one more than the sum of its rows' versions: rows are never deleted here and
every change raises a version, so the number only grows.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Final
from uuid import uuid7

import structlog
from sqlalchemy import column, select, table
from sqlalchemy.exc import IntegrityError

from clinic.compliance.app.privacy_mail import PendingNotice, PrivacyMail
from clinic.compliance.domain.privacy import CATEGORIES, RetentionAction, RetentionBelowMinimum, floor_of
from clinic.compliance.infra.models import RetentionPolicy
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.payments.app.common import require_fresh_sign_in
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import FieldProblem, PreconditionFailed, ValidationProblem
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

MAX_PERIOD_DAYS: Final = 36_500


@dataclass(frozen=True, slots=True)
class RetentionClass:
    code: str
    min_days: int
    default_days: int | None
    max_days: int | None


@dataclass(frozen=True, slots=True)
class PolicyView:
    data_category: str
    class_code: str
    floor_days: int
    default_days: int | None
    period_days: int | None  # None: no rule yet and the class leaves the period to the hospital
    action: str
    status: str  # "default" when no rule has been saved for the category


@dataclass(frozen=True, slots=True)
class PoliciesView:
    policies: tuple[PolicyView, ...]
    version: int


@dataclass(frozen=True, slots=True)
class PolicyChange:
    data_category: str
    period_days: int
    action: RetentionAction


class RetentionPolicies:
    def __init__(
        self,
        sessions: SessionSource,
        audit: AuditWriter,
        mail: PrivacyMail,
        platform_schema: str,
        *,
        step_up_max_age: timedelta,
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._mail = mail
        self._step_up_max_age = step_up_max_age
        self._classes = table(
            "retention_classes",
            column("code"),
            column("min_days"),
            column("default_days"),
            column("max_days"),
            schema=platform_schema,
        )

    async def read(self, principal: StaffPrincipal) -> PoliciesView:
        principal.access.authorize(Permission.RETENTION_MANAGE, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            classes = await self._read_classes(uow)
            rows = await self._rows(uow, lock=False)
            return _view(classes, rows)

    async def update(
        self,
        principal: StaffPrincipal,
        changes: Sequence[PolicyChange],
        expected_version: int,
        origin: Origin,
    ) -> PoliciesView:
        principal.access.authorize(Permission.RETENTION_MANAGE, HOSPITAL)
        _no_repeats(changes)
        pending: PendingNotice | None = None
        try:
            async with UnitOfWork(self._sessions, current_tenant()) as uow:
                await require_fresh_sign_in(
                    uow, principal, self._step_up_max_age, "Please sign in again to change retention periods."
                )
                classes = await self._read_classes(uow)
                _check(changes, classes)
                rows = await self._rows(uow, lock=True)
                if policies_version(rows.values()) != expected_version:
                    raise PreconditionFailed()
                before = {category: (row.period_days, row.action) for category, row in rows.items()}
                changed = []
                for change in changes:
                    row = rows.get(change.data_category)
                    if row is None:
                        row = RetentionPolicy(
                            id=uuid7(),
                            data_category=change.data_category,
                            retention_class_code=CATEGORIES[change.data_category],
                            period_days=change.period_days,
                            action=change.action,
                        )
                        uow.session.add(row)
                        rows[change.data_category] = row
                    elif (row.period_days, row.action) != (change.period_days, change.action):
                        row.period_days = change.period_days
                        row.action = change.action
                        # A changed rule waits for a new dry run and for the DPO to enable it (data LLD 5.2).
                        row.status = "draft"
                        row.dry_run_at = None
                        row.dry_run_counts_doc = None
                        row.enabled_by = None
                        row.enabled_at = None
                        row.version += 1
                    else:
                        continue
                    changed.append(change.data_category)
                await uow.session.flush()
                if changed:
                    self._audit.write(
                        uow.session,
                        AuditEntry(
                            action="privacy.retention_changed",
                            entity_type="retention_policies",
                            entity_id=str(uow.context.tenant_id),
                            before={category: list(value) for category, value in sorted(before.items())},
                            after={c: [r.period_days, r.action] for c, r in sorted(rows.items())},
                            args={"categories": sorted(changed)},
                            ip=origin.ip,
                            user_agent=origin.user_agent,
                        ),
                    )
                    pending = await self._mail.prepare(uow, "retention periods", principal.display_name)
                view = _view(classes, rows)
        except IntegrityError as exc:  # another change created the same category's rule meanwhile
            raise PreconditionFailed() from exc
        if pending is not None:
            await self._mail.send(pending)
            log.info("retention_policies_changed", categories=sorted(changed))
        return view

    async def _read_classes(self, uow: UnitOfWork) -> dict[str, RetentionClass]:
        found = await uow.session.execute(
            select(self._classes).where(self._classes.c.code.in_(set(CATEGORIES.values())))
        )
        return {
            row.code: RetentionClass(row.code, row.min_days, row.default_days, row.max_days) for row in found
        }

    @staticmethod
    async def _rows(uow: UnitOfWork, *, lock: bool) -> dict[str, RetentionPolicy]:
        query = select(RetentionPolicy).order_by(RetentionPolicy.data_category)
        found = await uow.session.scalars(query.with_for_update() if lock else query)
        return {row.data_category: row for row in found}


def policies_version(rows: Iterable[RetentionPolicy]) -> int:
    """The collection's ETag: one more than the sum of its rows' versions (module docstring)."""
    return 1 + sum(row.version for row in rows)


def _no_repeats(changes: Sequence[PolicyChange]) -> None:
    seen: set[str] = set()
    for index, change in enumerate(changes):
        if change.data_category in seen:
            raise ValidationProblem(
                "Each category can be set once.",
                [FieldProblem(f"/policies/{index}/data_category", "duplicate", "Set each category once.")],
            )
        seen.add(change.data_category)


def _check(changes: Sequence[PolicyChange], classes: Mapping[str, RetentionClass]) -> None:
    for index, change in enumerate(changes):
        code = CATEGORIES.get(change.data_category)
        known = classes.get(code) if code is not None else None
        if known is None:
            raise ValidationProblem(
                "That data category is not known.",
                [FieldProblem(f"/policies/{index}/data_category", "unknown", "Choose a listed category.")],
            )
        floor = floor_of(change.data_category, known.min_days)
        if change.period_days < floor:
            raise RetentionBelowMinimum(
                f"{change.data_category} must be kept at least {floor} days.",
                data_category=change.data_category,
                minimum_days=floor,
            )
        ceiling = known.max_days or MAX_PERIOD_DAYS
        if change.period_days > ceiling:
            raise ValidationProblem(
                "The period is too long.",
                [FieldProblem(f"/policies/{index}/period_days", "too_long", f"Use at most {ceiling} days.")],
            )


def _view(classes: Mapping[str, RetentionClass], rows: Mapping[str, RetentionPolicy]) -> PoliciesView:
    policies = []
    for category, code in CATEGORIES.items():
        known = classes.get(code)
        if known is None:  # p012 not applied: nothing can be shown or saved for the category
            continue
        row = rows.get(category)
        policies.append(
            PolicyView(
                data_category=category,
                class_code=code,
                floor_days=floor_of(category, known.min_days),
                default_days=known.default_days,
                period_days=row.period_days if row is not None else known.default_days,
                action=row.action if row is not None else "delete",
                status=row.status if row is not None else "default",
            )
        )
    return PoliciesView(tuple(policies), policies_version(rows.values()))
