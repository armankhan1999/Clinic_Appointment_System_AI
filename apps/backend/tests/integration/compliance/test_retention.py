"""Retention runs and legal holds (E02-S05-T02; E02-S05-AC1, AC3, AC5, AC6): a dry run deletes nothing and is
the gate to enabling a rule; the nightly job purges per enabled rule, lists held records per hold id, resumes
a cut-short run from its cursor without doing anything twice, and touches one tenant; a hold needs the DPO, a
fresh sign-in and the hospital's own record."""

import json
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from clinic.compliance.app import retention
from clinic.compliance.app.legal_holds import LegalHolds
from clinic.compliance.app.retention import RetentionRuns, apply_retention
from clinic.compliance.domain.privacy import RetentionDryRunRequired, RetentionNotApplied
from clinic.config import Settings
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.errors import Forbidden, NotFound, PreconditionFailed, StepUpRequired
from clinic.shared.tenancy import TENANT_1_ID

from ..test_identity_tables import add_tenant_b
from ..test_outbox_relay import context
from ..test_tenant_foundation import TENANT_B_ID, schema_tx
from .test_privacy_settings import DPO_PERMISSIONS, ORIGIN, STEP_UP, KeptAudit, principal, staff
from .test_retention_functions import UNPURGED, _chat, _hold, _person, maintenance, old_partition
from .test_rights_intake import Factory

__all__ = ["maintenance", "old_partition"]

DESK = frozenset({"tenant.read", "patients.read"})


async def _rule(engine: AsyncEngine, schema: str, category: str, days: int, code: str = "RC-COMM") -> None:
    async with schema_tx(engine, schema, TENANT_1_ID) as conn:
        await conn.execute(
            text(
                "insert into retention_policies (data_category, retention_class_code, period_days) "
                "values (:c, :code, :d)"
            ),
            {"c": category, "code": code, "d": days},
        )


async def _version(engine: AsyncEngine, schema: str) -> int:
    async with schema_tx(engine, schema, TENANT_1_ID) as conn:
        return int(await conn.scalar(text("select 1 + coalesce(sum(version), 0) from retention_policies")))


async def _runs(engine: AsyncEngine, schema: str) -> list[tuple[object, ...]]:
    async with schema_tx(engine, schema, TENANT_1_ID) as conn:
        found = await conn.execute(
            text(
                "select kind, status, counts_doc, held_doc, cursor_doc, error_code from retention_runs "
                "order by started_at, id"
            )
        )
        return [tuple(row) for row in found]


def _doc(value: object) -> object:
    return json.loads(value) if isinstance(value, str) else value


async def test_ac1_ac3_ac6_dry_run_gates_enabling_and_the_night_purges_unheld_records_of_one_tenant(
    settings: Settings,
    session_factory: Factory,
    migrator_engine: AsyncEngine,
    maintenance: DbRouter,
    old_partition: datetime,
) -> None:
    schema, at = settings.db_test_schema, old_partition
    await add_tenant_b(migrator_engine, schema)
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        held_person, held_holder = await _person(conn, TENANT_1_ID, "+919800300001")
        free_person, free_holder = await _person(conn, TENANT_1_ID, "+919800300002")
        held_chat = await _chat(conn, TENANT_1_ID, held_holder, held_person, at, 1)
        free_chat = await _chat(conn, TENANT_1_ID, free_holder, free_person, at, 2)
        hold = await _hold(conn, TENANT_1_ID, held_person)
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        b_person, b_holder = await _person(conn, TENANT_B_ID, "+919800300003")
        b_chat = await _chat(conn, TENANT_B_ID, b_holder, b_person, at, 1)
    await _rule(migrator_engine, schema, "chat_messages", 365)
    await _rule(migrator_engine, schema, "reports", 365, "RC-CLIN")
    audit = KeptAudit()
    runs = RetentionRuns(session_factory, audit, step_up_max_age=STEP_UP)
    dpo = principal(await staff(session_factory, "dpo-ret@hospital.example"), "dpo", DPO_PERMISSIONS)

    with pytest.raises(RetentionDryRunRequired):
        await runs.set_enabled(dpo, "chat_messages", True, await _version(migrator_engine, schema), ORIGIN)
    before = await _version(migrator_engine, schema)
    dry = await runs.dry_run(dpo, ORIGIN)

    counts = {c.data_category: (c.due, dict(c.held), c.applied) for c in dry.categories}
    assert counts == {"chat_messages": (2, {str(hold): 1}, True), "reports": (0, {}, False)}
    assert await _scalar(migrator_engine, schema, free_chat) == 2  # a dry run deletes nothing
    with pytest.raises(PreconditionFailed):  # the counts changed the rules' versions
        await runs.set_enabled(dpo, "chat_messages", True, before, ORIGIN)
    with pytest.raises(RetentionNotApplied):
        await runs.set_enabled(dpo, "reports", True, dry.version, ORIGIN)
    stale = principal(dpo.user_id, "dpo", DPO_PERMISSIONS, signed_in_ago=STEP_UP * 2)
    with pytest.raises(StepUpRequired):
        await runs.set_enabled(stale, "chat_messages", True, dry.version, ORIGIN)
    with pytest.raises(Forbidden):
        await runs.dry_run(principal(dpo.user_id, "receptionist", DESK), ORIGIN)
    await runs.set_enabled(dpo, "chat_messages", True, dry.version, ORIGIN)
    assert [e.action for e in audit.entries] == ["retention.dry_run", "retention.rule_enabled"]

    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        changed = await apply_retention(uow, datetime.now(UTC))

    assert changed == 2
    assert await _scalar(migrator_engine, schema, free_chat) == 0
    assert await _scalar(migrator_engine, schema, held_chat) == 1
    assert await _scalar(migrator_engine, schema, b_chat, TENANT_B_ID) == 1
    _, (kind, status, counts_doc, held_doc, cursor_doc, error) = await _runs(migrator_engine, schema)
    assert (kind, status, cursor_doc, error) == ("apply", "completed", None, None)
    assert _doc(counts_doc) == {"chat_messages": {"affected": 2}}
    assert _doc(held_doc) == {"chat_messages": {str(hold): 1}}
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        audited = (
            await conn.execute(text("select args_json from audit_log where action = 'retention.run'"))
        ).scalar_one()
    assert _doc(audited) == {
        "affected": {"chat_messages": 2},
        "held": {"chat_messages": 1},
        "more_remaining": False,
    }


async def _scalar(engine: AsyncEngine, schema: str, chat: uuid.UUID, tenant: uuid.UUID = TENANT_1_ID) -> int:
    async with schema_tx(engine, schema, tenant) as conn:
        return int(await conn.scalar(text(UNPURGED), {"c": chat}))


async def test_ac5_a_cut_short_run_is_resumed_from_its_cursor_and_nothing_is_done_twice(
    settings: Settings,
    clean_db: None,
    migrator_engine: AsyncEngine,
    maintenance: DbRouter,
    old_partition: datetime,
) -> None:
    schema, at = settings.db_test_schema, old_partition
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        person, holder = await _person(conn, TENANT_1_ID, "+919800400001")
        chat = await _chat(conn, TENANT_1_ID, holder, person, at, 3)
        first = (
            await conn.execute(
                text(
                    "select id, created_at from messages where conversation_id = :c order by created_at, id"
                ),
                {"c": chat},
            )
        ).first()
        assert first is not None
        # What a run that died after its first batch leaves: that batch committed with its cursor.
        await conn.execute(
            text("update messages set body_ct = null, body_purged_at = now() where id = :id"),
            {"id": first.id},
        )
        cursor = {"chat_messages": {"held": True, "done": False, "after_at": first.created_at.isoformat(),
                                    "after_key": str(first.id)}}  # fmt: skip
        await conn.execute(
            text(
                "insert into retention_runs (kind, status, counts_doc, cursor_doc, error_code, started_at) "
                "values ('apply', 'failed', cast(:counts as jsonb), cast(:cursor as jsonb), "
                "'OperationalError', now() - interval '1 day')"
            ),
            {"counts": json.dumps({"chat_messages": {"affected": 1}}), "cursor": json.dumps(cursor)},
        )
    await _rule(migrator_engine, schema, "chat_messages", 365)
    dpo = uuid.uuid7()
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        await conn.execute(
            text(
                "insert into staff_users (id, email, display_name) "
                "values (:id, 'dpo-r@hospital.example', 'DPO')"
            ),
            {"id": dpo},
        )
        await conn.execute(
            text(
                "update retention_policies set status = 'enabled', dry_run_at = now(), enabled_by = :dpo, "
                "enabled_at = now()"
            ),
            {"dpo": dpo},
        )

    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        resumed = await apply_retention(uow, datetime.now(UTC))
    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        again = await apply_retention(uow, datetime.now(UTC))

    assert (resumed, again) == (2, 0)
    assert await _scalar(migrator_engine, schema, chat) == 0
    failed, tonight, tomorrow = await _runs(migrator_engine, schema)
    assert (failed[1], failed[4]) == ("failed", None)  # its cursor was taken over, once
    assert _doc(tonight[2]) == {"chat_messages": {"affected": 2}}
    assert _doc(tomorrow[2]) == {"chat_messages": {"affected": 0}}


async def test_ac2_a_rule_disabled_during_a_run_stops_before_the_next_batch(
    settings: Settings,
    clean_db: None,
    migrator_engine: AsyncEngine,
    maintenance: DbRouter,
    old_partition: datetime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema, at = settings.db_test_schema, old_partition
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        person, holder = await _person(conn, TENANT_1_ID, "+919800400002")
        chat = await _chat(conn, TENANT_1_ID, holder, person, at, 3)
    await _rule(migrator_engine, schema, "chat_messages", 365)
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        dpo = uuid.uuid7()
        await conn.execute(
            text("insert into staff_users (id, email, display_name) values (:id, 'dpo-c@h.example', 'DPO')"),
            {"id": dpo},
        )
        await conn.execute(
            text("update retention_policies set status = 'enabled', dry_run_at = now(), enabled_by = :dpo"),
            {"dpo": dpo},
        )

    checked = retention._rule_unchanged
    calls = 0

    async def dpo_disables_before_the_second_batch(
        session: AsyncSession, category: str, period_days: int
    ) -> bool:
        nonlocal calls
        calls += 1
        if calls == 2:  # the first batch has committed; the DPO's change commits before this batch's check
            async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
                await conn.execute(
                    text("update retention_policies set status = 'disabled', version = version + 1")
                )
        return await checked(session, category, period_days)

    monkeypatch.setattr(retention, "BATCH", 2)
    monkeypatch.setattr(retention, "_rule_unchanged", dpo_disables_before_the_second_batch)
    async with UnitOfWork(maintenance, context(TENANT_1_ID)) as uow:
        changed = await apply_retention(uow, datetime.now(UTC))

    assert (changed, calls) == (2, 2)
    assert await _scalar(migrator_engine, schema, chat) == 1  # the second batch purged nothing
    ((kind, status, counts, _, cursor, error),) = await _runs(migrator_engine, schema)
    assert (kind, status, error, cursor) == ("apply", "completed", None, None)
    assert _doc(counts) == {"chat_messages": {"affected": 2}}


async def test_ac3_holds_need_the_dpo_a_fresh_sign_in_and_the_hospitals_own_record(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        mine, _ = await _person(conn, TENANT_1_ID, "+919800500001")
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        theirs, _ = await _person(conn, TENANT_B_ID, "+919800500002")
    audit = KeptAudit()
    holds = LegalHolds(session_factory, audit, step_up_max_age=STEP_UP)
    dpo = principal(await staff(session_factory, "dpo-hold@hospital.example"), "dpo", DPO_PERMISSIONS)

    with pytest.raises(NotFound):
        await holds.place(dpo, "patient", theirs, "Court order", ORIGIN, idempotency_key="hold-key-0001")
    stale = principal(dpo.user_id, "dpo", DPO_PERMISSIONS, signed_in_ago=STEP_UP * 2)
    with pytest.raises(StepUpRequired):
        await holds.place(stale, "patient", mine, "Court order", ORIGIN, idempotency_key="hold-key-0002")
    with pytest.raises(Forbidden):
        await holds.list(principal(dpo.user_id, "receptionist", DESK), "active")
    placed = await holds.place(dpo, "patient", mine, "Court order", ORIGIN, idempotency_key="hold-key-0003")
    replay = await holds.place(dpo, "patient", mine, "Court order", ORIGIN, idempotency_key="hold-key-0003")
    assert (replay.id, replay.replayed) == (placed.id, True)
    assert [h.id for h in await holds.list(dpo, "active")] == [placed.id]

    with pytest.raises(PreconditionFailed):
        await holds.release(dpo, placed.id, "Case closed", placed.version + 1, ORIGIN)
    released = await holds.release(dpo, placed.id, "Case closed", placed.version, ORIGIN)
    assert (released.status, released.release_reason) == ("released", "Case closed")
    assert await holds.list(dpo, "active") == ()
    assert [e.action for e in audit.entries] == ["legal_hold.placed", "legal_hold.released"]
    assert all("Court order" not in json.dumps(dict(e.args)) for e in audit.entries)
