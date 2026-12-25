"""Revision 0055's retention functions (E02-S05-T01; E02-S05-AC1 to AC4, AC6): the dry run counts without
deleting, a batch skips every held record and lists nothing it may not touch, audit and security logs keep 365
days whatever the period, a rerun after a cut-short run changes nothing twice, and one tenant's call never
reaches another tenant's rows. Only the maintenance role may run a batch."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import DbTarget, Settings
from clinic.shared.db import DbRouter, UnitOfWork
from clinic.shared.tenancy import TENANT_1_ID

from ..test_identity_tables import add_tenant_b
from ..test_outbox_relay import context
from ..test_tenant_foundation import TENANT_B_ID, schema_tx

OLD = timedelta(days=400)


@pytest.fixture
async def maintenance(settings: Settings) -> AsyncIterator[DbRouter]:
    router = DbRouter.from_settings(settings, DbTarget.maintenance(settings, settings.db_test_schema))
    yield router
    await router.dispose()


@pytest.fixture
async def old_partition(settings: Settings, migrator_engine: AsyncEngine) -> AsyncIterator[datetime]:
    """messages holds this month onwards (revision 0014); a month 400 days back is made for the test, with
    the same row security, and dropped after it."""
    at = datetime.now(UTC) - OLD
    month = at.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    following = (month + timedelta(days=32)).replace(day=1)
    name = f"messages_y{month:%Y}m{month:%m}"
    async with schema_tx(migrator_engine, settings.db_test_schema) as conn:
        await conn.execute(text("SET LOCAL lock_timeout = '10s'"))
        if (await conn.scalar(text("select to_regclass(:name)"), {"name": name})) is None:
            await conn.execute(
                text(
                    f"CREATE TABLE {name} PARTITION OF messages "
                    f"FOR VALUES FROM ('{month.isoformat()}') TO ('{following.isoformat()}')"
                )
            )
            await conn.execute(text(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY"))
            await conn.execute(text(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY"))
    yield at
    async with schema_tx(migrator_engine, settings.db_test_schema) as conn:
        await conn.execute(text("SET LOCAL lock_timeout = '10s'"))
        await conn.execute(text(f"DROP TABLE IF EXISTS {name}"))


async def _person(conn: AsyncConnection, tenant: uuid.UUID, phone: str) -> tuple[uuid.UUID, uuid.UUID]:
    person, holder = uuid.uuid7(), uuid.uuid7()
    await conn.execute(
        text(
            "insert into patients (tenant_id, id, phone, full_name, registered_via) "
            "values (:t, :id, :phone, 'Ravi Kumar', 'staff')"
        ),
        {"t": tenant, "id": person, "phone": phone},
    )
    await conn.execute(
        text("insert into account_holders (tenant_id, id, telegram_user_id) values (:t, :id, :tg)"),
        {"t": tenant, "id": holder, "tg": int(phone[-6:])},
    )
    await conn.execute(
        text(
            "insert into family_links (tenant_id, account_holder_id, patient_id, relationship) "
            "values (:t, :holder, :person, 'self')"
        ),
        {"t": tenant, "holder": holder, "person": person},
    )
    return person, holder


async def _chat(
    conn: AsyncConnection, tenant: uuid.UUID, holder: uuid.UUID, person: uuid.UUID, at: datetime, n: int
) -> uuid.UUID:
    account, conversation = uuid.uuid7(), uuid.uuid7()
    await conn.execute(
        text(
            "insert into channel_accounts (tenant_id, id, channel, provider, external_account_id) "
            "values (:t, :id, 'whatsapp', 'meta_whatsapp_cloud', cast(cast(:id as uuid) as text))"
        ),
        {"t": tenant, "id": account},
    )
    await conn.execute(
        text(
            "insert into conversations (tenant_id, id, channel_account_id, channel, external_thread_key_ct, "
            "external_thread_key_bidx, enc_key_version, bidx_key_version, account_holder_id, patient_id, "
            "created_at, last_inbound_at) values (:t, :id, :account, 'whatsapp', 'sealed', "
            "sha256(uuid_send(:id)), 1, 1, :holder, :person, :at, :at)"
        ),
        {"t": tenant, "id": conversation, "account": account, "holder": holder, "person": person, "at": at},
    )
    for i in range(n):
        await conn.execute(
            text(
                "insert into messages (tenant_id, id, conversation_id, direction, sender_kind, kind, "
                "body_ct, enc_key_version, status, body_purge_after, created_at) values (:t, :id, :c, "
                "'inbound', 'patient', 'text', '\\x01', 1, 'received', :at, :at)"
            ),
            {"t": tenant, "id": uuid.uuid7(), "c": conversation, "at": at + timedelta(minutes=i)},
        )
    return conversation


async def _call(conn: AsyncConnection, tenant: uuid.UUID, holder: uuid.UUID, at: datetime) -> uuid.UUID:
    call = uuid.uuid7()
    await conn.execute(
        text(
            "insert into calls (tenant_id, id, account_holder_id, direction, did_number, provider, "
            "provider_call_id, started_at, transcript_ct, enc_key_version) values (:t, :id, :holder, "
            "'inbound', '08000000000', 'exotel', :pid, :at, '\\x01', 1)"
        ),
        {"t": tenant, "id": call, "holder": holder, "pid": call.hex, "at": at},
    )
    return call


async def _counts(conn: AsyncConnection, tenant: uuid.UUID, days: int, surface: str = "log") -> None:
    await conn.execute(
        text(
            "insert into redaction_counts (tenant_id, count_date, entity_type, surface, redacted) "
            "values (:t, current_date - cast(:days as integer), 'PHONE', :surface, 3)"
        ),
        {"t": tenant, "days": days, "surface": surface},
    )


async def _hold(conn: AsyncConnection, tenant: uuid.UUID, person: uuid.UUID) -> uuid.UUID:
    staff, hold = uuid.uuid7(), uuid.uuid7()
    await conn.execute(
        text("insert into staff_users (tenant_id, id, email, display_name) values (:t, :id, :email, 'DPO')"),
        {"t": tenant, "id": staff, "email": f"dpo-h-{staff.hex[-12:]}@hospital.example"},
    )
    await conn.execute(
        text(
            "insert into legal_holds (tenant_id, id, scope, patient_id, reason, placed_by) "
            "values (:t, :id, 'patient', :person, 'Court order 12/2026', :staff)"
        ),
        {"t": tenant, "id": hold, "person": person, "staff": staff},
    )
    return hold


async def _call_fn(router: DbRouter, schema: str, sql: str, **values: Any) -> list[Any]:
    async with UnitOfWork(router, context(TENANT_1_ID)) as uow:
        statement = text(f"SELECT * FROM {schema}.{sql}")  # noqa: S608  # the test schema's name from settings
        return list((await uow.session.execute(statement, values)).all())


def _batch(category: str, days: int) -> str:
    return f"retention_batch('{category}', {days}, :after_at, :after, :n)"


def _held(value: object) -> object:
    """jsonb comes back as text through asyncpg without a codec."""
    return json.loads(value) if isinstance(value, str) else value


async def _scalar(engine: AsyncEngine, schema: str, tenant: uuid.UUID, sql: str, **values: Any) -> Any:
    async with schema_tx(engine, schema, tenant) as conn:
        return await conn.scalar(text(sql), values)


UNPURGED = "select count(*) from messages where conversation_id = :c and body_ct is not null"


async def test_chat_bodies_go_in_batches_except_held_and_other_tenants_and_a_rerun_changes_nothing(
    settings: Settings,
    clean_db: None,
    migrator_engine: AsyncEngine,
    maintenance: DbRouter,
    old_partition: datetime,
) -> None:
    schema, at = settings.db_test_schema, old_partition
    await add_tenant_b(migrator_engine, schema)
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        held_person, held_holder = await _person(conn, TENANT_1_ID, "+919800100001")
        free_person, free_holder = await _person(conn, TENANT_1_ID, "+919800100002")
        held_chat = await _chat(conn, TENANT_1_ID, held_holder, held_person, at, 2)
        free_chat = await _chat(conn, TENANT_1_ID, free_holder, free_person, at, 3)
        # Old messages, but the conversation went on this month: its bodies are not yet past the period.
        live_chat = await _chat(conn, TENANT_1_ID, free_holder, free_person, at, 1)
        await conn.execute(
            text(
                "insert into messages (id, conversation_id, direction, sender_kind, kind, body_ct, "
                "enc_key_version, status, body_purge_after) values (:id, :c, 'inbound', 'patient', 'text', "
                "'\\x01', 1, 'received', now())"
            ),
            {"id": uuid.uuid7(), "c": live_chat},
        )
        hold = await _hold(conn, TENANT_1_ID, held_person)
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        b_person, b_holder = await _person(conn, TENANT_B_ID, "+919800100003")
        b_chat = await _chat(conn, TENANT_B_ID, b_holder, b_person, at, 2)

    [(due, oldest, held)] = await _call_fn(maintenance, schema, "retention_preview('chat_messages', 365)")
    assert (due, _held(held)) == (3, {str(hold): 2})
    assert abs(oldest - at) < timedelta(seconds=1)
    assert await _scalar(migrator_engine, schema, TENANT_1_ID, UNPURGED, c=free_chat) == 3  # nothing deleted

    # A batch of two, then the rest from its cursor, as a resumed run does.
    [(first, last_at, last_key)] = await _call_fn(
        maintenance, schema, _batch("chat_messages", 365), after_at=None, after=None, n=2
    )
    assert first == 2
    assert last_at is not None
    assert last_key is not None
    [(rest, _, _)] = await _call_fn(
        maintenance, schema, _batch("chat_messages", 365), after_at=last_at, after=last_key, n=5000
    )
    [(again, again_at, _)] = await _call_fn(
        maintenance, schema, _batch("chat_messages", 365), after_at=None, after=None, n=5000
    )

    assert (rest, again, again_at) == (1, 0, None)
    assert await _scalar(migrator_engine, schema, TENANT_1_ID, UNPURGED, c=free_chat) == 0
    assert await _scalar(migrator_engine, schema, TENANT_1_ID, UNPURGED, c=held_chat) == 2
    assert await _scalar(migrator_engine, schema, TENANT_1_ID, UNPURGED, c=live_chat) == 2
    assert await _scalar(migrator_engine, schema, TENANT_B_ID, UNPURGED, c=b_chat) == 2
    purged = await _scalar(
        migrator_engine,
        schema,
        TENANT_1_ID,
        "select count(*) from messages where conversation_id = :c and body_purged_at is not null",
        c=free_chat,
    )
    assert purged == 3


async def test_transcripts_skip_a_held_patients_holder_and_logs_keep_365_days_whatever_the_period(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    schema, at = settings.db_test_schema, datetime.now(UTC) - OLD
    await add_tenant_b(migrator_engine, schema)
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        held_person, held_holder = await _person(conn, TENANT_1_ID, "+919800200001")
        _, free_holder = await _person(conn, TENANT_1_ID, "+919800200002")
        held_call = await _call(conn, TENANT_1_ID, held_holder, at)
        free_call = await _call(conn, TENANT_1_ID, free_holder, at)
        recent_call = await _call(conn, TENANT_1_ID, free_holder, datetime.now(UTC) - timedelta(days=10))
        hold = await _hold(conn, TENANT_1_ID, held_person)
        for days in (400, 366, 364, 10):
            await _counts(conn, TENANT_1_ID, days)
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await _counts(conn, TENANT_B_ID, 400)

    [(due, _, held)] = await _call_fn(maintenance, schema, "retention_preview('transcripts', 1)")
    # The communications floor is 30 days: the 10-day-old call is not due even with a 1-day period.
    assert (due, _held(held)) == (1, {str(hold): 1})
    [(done, _, _)] = await _call_fn(
        maintenance, schema, _batch("transcripts", 1), after_at=None, after=None, n=5000
    )
    assert done == 1
    transcript = "select transcript_ct is not null from calls where id = :id"
    assert await _scalar(migrator_engine, schema, TENANT_1_ID, transcript, id=free_call) is False
    assert await _scalar(migrator_engine, schema, TENANT_1_ID, transcript, id=held_call) is True
    assert await _scalar(migrator_engine, schema, TENANT_1_ID, transcript, id=recent_call) is True

    # A 1-day rule on the security log still keeps 365 days (E02-S05-AC4).
    [(log_due, _, _)] = await _call_fn(maintenance, schema, "retention_preview('security_log', 1)")
    [(deleted, _, _)] = await _call_fn(
        maintenance, schema, _batch("security_log", 1), after_at=None, after=None, n=5000
    )
    assert (log_due, deleted) == (2, 2)
    kept = "select array_agg(current_date - count_date order by count_date) from redaction_counts"
    assert await _scalar(migrator_engine, schema, TENANT_1_ID, kept) == [364, 10]
    assert await _scalar(migrator_engine, schema, TENANT_B_ID, "select count(*) from redaction_counts") == 1
    [(audit_due, _, _)] = await _call_fn(maintenance, schema, "retention_preview('audit_log', 1)")
    assert audit_due == 0  # no audit row here is a year old


async def test_categories_not_applied_yet_unknown_ones_and_runtime_roles_are_refused(
    settings: Settings, clean_db: None, test_engine: AsyncEngine, maintenance: DbRouter
) -> None:
    schema = settings.db_test_schema
    for category, state in (("audit_log", "0A000"), ("reports", "0A000"), ("everything", "22023")):
        with pytest.raises(DBAPIError) as refused:
            await _call_fn(maintenance, schema, _batch(category, 400), after_at=None, after=None, n=10)
        assert getattr(refused.value.orig, "sqlstate", None) == state
    with pytest.raises(DBAPIError) as too_big:
        await _call_fn(maintenance, schema, _batch("chat_messages", 400), after_at=None, after=None, n=5001)
    assert getattr(too_big.value.orig, "sqlstate", None) == "22023"

    # The app role may count (the DPO's dry run) but not delete, and nobody counts without a tenant.
    async with test_engine.connect() as conn, conn.begin():
        await conn.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": str(TENANT_1_ID)})
        await conn.execute(text(f"SELECT * FROM {schema}.retention_preview('chat_messages', 365)"))  # noqa: S608  # the test schema's name from settings
    async with test_engine.connect() as conn, conn.begin():
        await conn.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": str(TENANT_1_ID)})
        with pytest.raises(DBAPIError) as denied:
            await conn.execute(
                text(f"SELECT * FROM {schema}.retention_batch('chat_messages', 365, NULL, NULL, 10)")  # noqa: S608  # the test schema's name from settings
            )
    assert getattr(denied.value.orig, "sqlstate", None) == "42501"
    async with test_engine.connect() as conn, conn.begin():
        with pytest.raises(DBAPIError) as no_tenant:
            await conn.execute(text(f"SELECT * FROM {schema}.retention_preview('chat_messages', 365)"))  # noqa: S608  # the test schema's name from settings
    assert getattr(no_tenant.value.orig, "sqlstate", None) == "42501"
