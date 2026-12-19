"""Tenant revisions 0012 to 0016: consent ledger, patients, channels, voice and the Phase 1 channel tables
(data LLD 3.5, 3.7, 3.15, 4.1, 4.4; E02-S02-AC4, E06-S01-AC1, E12-S01).

What every table must have (columns, keys, checks, forced policies) is in test_schema_matches_models.py. All
names and numbers here are synthetic.
"""

import re
import subprocess
import uuid
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import run_alembic
from .test_tenant_foundation import fingerprints, reset_engines, schema_tx
from .test_tenant_keys import TENANT_B_ID
from .test_tenant_policies import every, run_each, updating

Factory = async_sessionmaker[AsyncSession]

CONSENT_AT = datetime(2026, 11, 2, 4, 30, tzinfo=UTC)
STAFF, DOCTOR, TELEGRAM, WALK_IN, OLD_WALK_IN, DELETED, APPOINTMENT = (
    uuid.UUID(f"0190a5f2-0000-7000-8000-0000000001{n:02d}") for n in range(7)
)

PHASE1_ROWS = {
    "staff": "insert into staff_users (id, username, display_name, password_hash, role) "
    "values (($1->>'staff')::uuid, 'riya', 'Riya', 'x', 'receptionist')",
    "doctor": "insert into doctors (id, name, specialty) values "
    "(($1->>'doctor')::uuid, 'Dr. Rao', 'General')",
    "patients": "insert into patients (id, telegram_user_id, phone, full_name, consent_at, consent_source, "
    "registered_via) values "
    "(($1->>'telegram')::uuid, 7001, '+919900000001', 'Asha Verma', ($1->>'at')::timestamptz, 'telegram', "
    "'bot'), "
    "(($1->>'walk_in')::uuid, null, '+919900000002', 'Ravi Nair', ($1->>'at')::timestamptz, 'staff_verbal', "
    "'staff'), "
    "(($1->>'old_walk_in')::uuid, null, '+919900000003', 'Meena Shah', ($1->>'at')::timestamptz, "
    "'staff_verbal', 'staff')",
    "deleted": "insert into patients (id, full_name, consent_at, consent_source, registered_via, deleted_at) "
    "values (($1->>'deleted')::uuid, 'Deleted patient', ($1->>'at')::timestamptz, 'telegram', 'bot', now())",
    # Only Ravi's registration was audited.
    "audit": "insert into audit_log (actor_type, actor_id, action, args_json, result, patient_id) "
    "values ('staff', $1->>'staff', 'patient.create', '{}', 'OK', ($1->>'walk_in')::uuid)",
    "appointment": "insert into appointments (id, patient_id, doctor_id, start_time, end_time, source) "
    "values (($1->>'appointment')::uuid, ($1->>'telegram')::uuid, ($1->>'doctor')::uuid, "
    "'2031-03-03 04:00+00', '2031-03-03 04:15+00', 'bot')",
    "notification": "insert into notifications (appointment_id, patient_id, kind, reason) values "
    "(($1->>'appointment')::uuid, ($1->>'telegram')::uuid, 'doctor_leave', 'leave')",
    "ticket": "insert into handoff_tickets (patient_id, reason) values "
    "(($1->>'telegram')::uuid, 'patient_requested')",
    "alert": "insert into emergency_alerts (telegram_user_id) values (7009)",
}
PHASE1_IDS = {
    "staff": str(STAFF), "doctor": str(DOCTOR), "telegram": str(TELEGRAM), "walk_in": str(WALK_IN),
    "old_walk_in": str(OLD_WALK_IN), "deleted": str(DELETED), "appointment": str(APPOINTMENT),
    "at": CONSENT_AT.isoformat(),
}  # fmt: skip
TENANT_B_ROWS = {
    "organisation": "insert into organisations (tenant_id, legal_name, display_name, kind) "
    "values (current_tenant_id(), 'Sunrise Hospitals', 'Sunrise Hospitals', 'chain')",
    "patient": "insert into patients (telegram_user_id, phone, full_name, consent_at, consent_source, "
    "registered_via) values (7001, '+919900000001', 'Asha Verma', ($1->>'at')::timestamptz, 'telegram', "
    "'bot')",
}


@pytest.fixture
async def at_head_again(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> AsyncIterator[None]:
    """The test may leave the schema at an older revision; the next test needs the newest one."""
    yield
    run_alembic(settings, "upgrade", "head")
    await reset_engines(migrator_engine, test_engine)


async def test_phase1_rows_survive_and_gain_consents_and_account_holders(
    settings: Settings, at_head_again: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Up with data in two tenants, down, and up again: every Phase 1 value is unchanged, each consent has its
    ledger row, and each Telegram patient an account holder with a `self` link."""
    schema = settings.db_test_schema
    run_alembic(settings, "downgrade", "0011")
    await reset_engines(migrator_engine, test_engine)
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, PHASE1_ROWS, PHASE1_IDS) == {**every(PHASE1_ROWS, 1), "patients": 3}
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        assert await run_each(conn, TENANT_B_ROWS, PHASE1_IDS) == every(TENANT_B_ROWS, 1)
    before = await fingerprints(migrator_engine, schema)

    run_alembic(settings, "upgrade", "head")
    await reset_engines(migrator_engine, test_engine)

    after = await fingerprints(migrator_engine, schema)
    assert {t: f for t, f in after.items() if t != "audit_log"} == {
        t: f for t, f in before.items() if t != "audit_log"
    }
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        ledger = (
            await conn.execute(
                text(
                    "select c.id, c.patient_id = c.id as own, c.channel, c.actor_kind, c.actor_id, "
                    "c.evidence_ref, c.recorded_at = :at as dated, c.purpose, c.action, "
                    "c.source, n.status || ' ' || n.version_no as notice, "
                    "n.body_sha256 = sha256(convert_to(n.body_text, 'UTF8')) as hashed "
                    "from consent_records c join notice_versions n on n.id = c.notice_version_id "
                    "order by c.id"
                ),
                {"at": CONSENT_AT},
            )
        ).all()
        holders = (
            await conn.execute(
                text(
                    "select h.id, h.telegram_user_id, h.preferred_channel, h.phone_bidx, l.patient_id, "
                    "l.relationship, l.can_book from account_holders h "
                    "join family_links l on l.account_holder_id = h.id"
                )
            )
        ).all()
        audited = await conn.scalar(
            text("select args_json->>'rows' from audit_log where action = 'consent.migrated'")
        )
        partitions = await conn.scalar(
            text("select count(*) from pg_inherits where inhparent = 'messages'::regclass")
        )
    common = ("booking_and_reminders", "given", "phase1_migration", "published 0", True)
    assert [tuple(row) for row in ledger] == [
        (TELEGRAM, True, "telegram", "patient", None, None, True, *common),
        (WALK_IN, True, "desk", "staff_verbal", STAFF, None, True, *common),
        (OLD_WALK_IN, True, "desk", "staff_verbal", None, "phase1:actor-unknown", True, *common),
        (DELETED, True, "telegram", "patient", None, None, True, *common),
    ]
    assert audited == "4"
    # Walk-ins wait for the job: a holder needs a number, and SQL has no key to encrypt one.
    assert [tuple(row) for row in holders] == [(TELEGRAM, 7001, "telegram", None, TELEGRAM, "self", True)]
    assert partitions == 4
    async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
        counts = (
            await conn.execute(
                text(
                    "select (select count(*) from consent_records), (select count(*) from account_holders), "
                    "(select count(*) from inbox_items)"
                )
            )
        ).one()
        assert tuple(counts) == (1, 1, 0)

    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        await conn.execute(
            text("update patients set date_of_birth = '1990-05-01' where id = :p"), {"p": TELEGRAM}
        )
        await conn.execute(
            text("update notifications set urgency = 'urgent' where patient_id = :p"), {"p": TELEGRAM}
        )
    refusals = {
        "0016": ("notifications", "update notifications set urgency = 'normal'"),
        "0013": ("patients", "update patients set date_of_birth = null"),
    }
    for revision, (table, undo) in refusals.items():
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "0011")
        assert f"{revision} downgrade refused" in caught.value.stderr
        assert f"{{'{table}': 1}}" in caught.value.stderr
        assert "Asha" not in caught.value.stderr + caught.value.stdout
        await reset_engines(migrator_engine)
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(text(undo))
    run_alembic(settings, "downgrade", "0011")
    await reset_engines(migrator_engine, test_engine)
    restored = await fingerprints(migrator_engine, schema)
    assert restored["patients"] == before["patients"]
    assert restored["notifications"] == before["notifications"]


# In the statements below: two ids of the tenant, and a well-formed blind index.
PLACEHOLDERS = {
    ":x": "($1->>'x')::uuid",
    ":y": "($1->>'y')::uuid",
    ":key": "decode(repeat('ab', 32), 'hex')",
}
PLACEHOLDER = re.compile(r"(?<!:):(?:x|y|key)\b")


def with_ids(rows: Mapping[str, str]) -> dict[str, str]:
    return {name: PLACEHOLDER.sub(lambda m: PLACEHOLDERS[m[0]], row) for name, row in rows.items()}


# One row of every new table, parents first. A tenant's rows share one id, so each reference names it.
PARENTS = {
    "staff_users": "insert into staff_users (id, username, display_name, password_hash, role) "
    "values (:x, 'riya', 'Riya', 'x', 'receptionist')",
    "patients": "insert into patients (id, phone, full_name, consent_at, consent_source, registered_via) "
    "values (:x, '+919900000001', 'Asha Verma', now(), 'telegram', 'bot'), "
    "(:y, '+919900000002', 'Asha Varma', now(), 'telegram', 'bot')",
    "branches": "insert into branches (id, code, name, kind, address, city, state_code, pincode, phone) "
    "values (:x, 'north', 'North', 'clinic', '12 MG Road', 'Pune', 'MH', '411001', '+912000000001')",
}
ROWS = {
    "notice_versions": "insert into notice_versions (id, kind, locale, version_no, body_text, body_sha256) "
    "values (:x, 'privacy_notice', 'hi', 1, 'Notice', sha256('Notice'))",
    "consent_records": "insert into consent_records (id, patient_id, purpose, action, notice_version_id, "
    "locale, channel, actor_kind) values (:x, :x, 'survey', 'given', :x, 'hi', 'whatsapp', 'patient')",
    "account_holders": "insert into account_holders (id, phone_ct, phone_bidx, phone_last4, enc_key_version, "
    "bidx_key_version) values (:x, 'sealed', :key, '0001', 1, 1)",
    "family_links": "insert into family_links (id, account_holder_id, patient_id, relationship) "
    "values (:x, :x, :x, 'self')",
    "person_identifiers": "insert into person_identifiers (id, patient_id, kind, issuer, value_ct, "
    "value_bidx, value_last4, enc_key_version, bidx_key_version) "
    "values (:x, :x, 'uhid', 'his', 'sealed', :key, '0001', 1, 1)",
    "abdm_transactions": "insert into abdm_transactions (id, kind, request_id) values (:x, 'scan_share', :x)",
    "identity_verifications": "insert into identity_verifications (id, patient_id, method, outcome) "
    "values (:x, :x, 'his_match', 'passed')",
    "merge_candidates": "insert into merge_candidates (id, patient_a_id, patient_b_id, score, reasons, "
    "detected_by) values (:x, :x, :y, 0.9, '{same_identifier}', 'nightly_job')",
    "merge_decisions": "insert into merge_decisions (id, merge_candidate_id, survivor_patient_id, "
    "merged_patient_id, decision, decided_by, reason) values (:x, :x, :x, :y, 'merge', :x, 'Same person')",
    "patient_change_requests": "insert into patient_change_requests (id, patient_id, field, new_value_ct, "
    "enc_key_version, requested_by, otp_verified_at) "
    "values (:x, :x, 'date_of_birth', 'sealed', 1, :x, now())",
    "abdm_counters": "insert into abdm_counters (id, branch_id, code, name) values (:x, :x, 'OPD1', 'OPD 1')",
    "scan_share_tokens": "insert into scan_share_tokens (id, abdm_counter_id, abdm_transaction_id, "
    "token_label, expires_at) values (:x, :x, :x, 'A-1', now())",
    "work_queues": "insert into work_queues (id, name, kind) values (:x, 'Front desk', 'front_desk')",
    "work_queue_members": "insert into work_queue_members (id, work_queue_id, staff_user_id) "
    "values (:x, :x, :x)",
    "channel_accounts": "insert into channel_accounts (id, channel, provider, external_account_id) "
    "values (:x, 'whatsapp', 'meta_whatsapp_cloud', '1001')",
    "message_templates": "insert into message_templates (id, channel_account_id, name, locale, category, "
    "body_text) values (:x, :x, 'reminder', 'hi', 'utility', 'Your visit is at {{1}}')",
    "conversations": "insert into conversations (id, channel_account_id, channel, external_thread_key_ct, "
    "external_thread_key_bidx, enc_key_version, bidx_key_version, status, work_queue_id, last_inbound_at) "
    "values (:x, :x, 'whatsapp', 'sealed', :key, 1, 1, 'waiting_staff', :x, now())",
    "messages": "insert into messages (id, conversation_id, direction, sender_kind, kind, status, "
    "body_purge_after) values (:x, :x, 'inbound', 'patient', 'text', 'received', now())",
    "channel_opt_outs": "insert into channel_opt_outs (id, account_holder_id, channel, source) "
    "values (:x, :x, 'sms', 'stop_keyword')",
    "calls": "insert into calls (id, direction, did_number, provider, provider_call_id, started_at) "
    "values (:x, 'inbound', '+918000000001', 'exotel', 'call-1', now())",
    "outbound_cli_flags": "insert into outbound_cli_flags (id, channel_account_id, source, noted_at) "
    "values (:x, :x, 'recipient_opt_out', now())",
    "call_transfers": "insert into call_transfers (id, call_id, work_queue_id) values (:x, :x, :x)",
    "callbacks": "insert into callbacks (id, account_holder_id, work_queue_id, reason_code, requested_via, "
    "due_at) values (:x, :x, :x, 'requested', 'staff', now())",
    "interaction_summaries": "insert into interaction_summaries (id, call_id, kind, summary_ct, "
    "enc_key_version, model) values (:x, :x, 'call', 'sealed', 1, 'model')",
}
APPEND_ONLY = {"consent_records", "identity_verifications", "merge_decisions", "outbound_cli_flags"}
TICKET = {"ticket": "insert into handoff_tickets (id, patient_id, reason) values (:x, :x, 'complaint')"}


async def test_the_new_tables_and_the_inbox_keep_tenants_apart(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """As the app role: the same phone number, queue and account in two tenants, and no way from one to the
    other. The inbox view follows its reader's tenant, not its owner's rights."""
    schema = settings.db_test_schema
    async with schema_tx(migrator_engine, schema, TENANT_B_ID) as conn:
        await run_each(conn, {"organisation": TENANT_B_ROWS["organisation"]})
    for tenant_id in (TENANT_1_ID, TENANT_B_ID):
        first, second = sorted((uuid.uuid7(), uuid.uuid7()))
        rows = with_ids({**PARENTS, **ROWS, **TICKET})
        async with schema_tx(test_engine, schema, tenant_id) as conn:
            written = await run_each(conn, rows, {"x": str(first), "y": str(second)})
        assert written == {**every(rows, 1), "patients": 2}

    other = str(TENANT_B_ID)
    theirs = f"where tenant_id = '{other}'"
    reads = {table: f"select from {table} {theirs}" for table in (*ROWS, "inbox_items")}
    inserts = {table: f"insert into {table} (tenant_id) values ('{other}')" for table in ROWS}  # noqa: S608  # constants
    deletes = {table: f"delete from {table} {theirs}" for table in ROWS}  # noqa: S608  # constants
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, reads) == every(reads, 0)
        refused = await run_each(conn, inserts)
        moved = await run_each(conn, updating(ROWS, f"'{other}'"))
        removed = await run_each(conn, deletes)
        options = await conn.scalar(
            text("select reloptions from pg_class where oid = 'inbox_items'::regclass")
        )
        assert options == ["security_invoker=true"]
        kinds = await conn.execute(text("select item_kind, channel, status from inbox_items order by 1"))
        assert [tuple(row) for row in kinds] == [
            ("call", "voice", "offered"),
            ("callback", "voice", "open"),
            ("conversation", "whatsapp", "waiting_staff"),
            ("handoff", "telegram", "open"),
        ]
    assert {table: str(outcome)[:5] for table, outcome in refused.items()} == every(ROWS, "42501")
    assert {table: str(outcome)[:5] for table, outcome in moved.items()} == every(ROWS, "42501")
    assert {t: outcome if outcome == 0 else str(outcome)[:5] for t, outcome in removed.items()} == {
        table: "42501" if table in APPEND_ONLY else 0 for table in ROWS
    }
    async with schema_tx(test_engine, schema) as conn:
        without_tenant = await run_each(
            conn, {table: f"select from {table}" for table in (*ROWS, "inbox_items")}
        )
        assert {str(outcome)[:5] for outcome in without_tenant.values()} == {"42501"}


async def test_evidence_and_printed_codes_do_not_change(
    settings: Settings, clean_db: None, test_engine: AsyncEngine
) -> None:
    """A published notice is frozen, only the revision writes migrated consents, and a counter keeps the code
    its QR carries (E02-S01, E02-S02-AC4, E08-S01-AC3). Partitions take no direct access."""
    ids = {"x": str(uuid.uuid7()), "y": str(uuid.uuid7())}
    parents = {**PARENTS, "notice_versions": ROWS["notice_versions"], "abdm_counters": ROWS["abdm_counters"]}
    partition = f"messages_y{datetime.now(UTC):%Y}m{datetime.now(UTC):%m}"
    changes = {
        "edit draft": "update notice_versions set body_text = 'Notice 2', body_sha256 = sha256('Notice 2')",
        "publish": "update notice_versions set status = 'published', published_at = now(), approved_by = :x",
        "edit published": "update notice_versions set body_text = 'Other'",
        "unpublish": "update notice_versions set status = 'draft'",
        "delete published": "delete from notice_versions",
        "retire": "update notice_versions set status = 'retired'",
        "forge": "insert into consent_records (patient_id, purpose, action, notice_version_id, locale, "
        "channel, actor_kind, source) values (:x, 'survey', 'given', :x, 'hi', 'web', 'patient', "
        "'phase1_migration')",
        "recode": "update abdm_counters set code = 'OPD2'",
        "print": "update abdm_counters set qr_issued_at = now()",
        "recode printed": "update abdm_counters set code = 'OPD3'",
        "read partition": f"select from {partition}",
    }
    async with schema_tx(test_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        await run_each(conn, with_ids(parents), ids)
        outcome = await run_each(conn, with_ids(changes), ids)
    assert {name: value if value == 1 else str(value)[:5] for name, value in outcome.items()} == {
        "edit draft": 1, "publish": 1, "edit published": "42501", "unpublish": "42501",
        "delete published": "42501", "retire": 1, "forge": "42501", "recode": 1, "print": 1,
        "recode printed": "23514", "read partition": "42501",
    }  # fmt: skip
