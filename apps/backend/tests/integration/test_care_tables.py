"""Tenant revision 0024: documents, prescriptions, reports, teleconsults and journeys (data LLD 3.10, 4.1;
E08, E15 to E17).

What every table must have (columns, keys, checks, forced policies) is in test_schema_matches_models.py. All
names and numbers here are synthetic.
"""

import subprocess
import uuid

import pytest
from rollback_proof import schema_objects
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import Settings
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import run_alembic
from .isolation import ISOLATED, isolation_of
from .test_identity_tables import add_tenant_b, phase1_rows
from .test_operations_tables import PARENTS as OPERATIONS_PARENTS
from .test_operations_tables import ROWS as OPERATIONS_ROWS
from .test_operations_tables import codes, with_id
from .test_tenant_foundation import TENANT_B_ID, reset_engines, schema_tx
from .test_tenant_policies import deleting, every, run_each, updating

# One row per table, parents first. A tenant's rows share one id, so each reference names it.
PARENTS = {
    **{table: OPERATIONS_PARENTS[table] for table in OPERATIONS_PARENTS if table != "audit_log"},
    "notice_versions": "insert into notice_versions (id, kind, locale, version_no, body_text, body_sha256) "
    "values (:x, 'privacy_notice', 'hi', 1, 'Notice', sha256('Notice'))",
    "consent_records": "insert into consent_records (id, patient_id, purpose, action, notice_version_id, "
    "locale, channel, actor_kind) values (:x, :x, 'survey', 'given', :x, 'hi', 'whatsapp', 'patient')",
}
ROWS = {
    "documents": "insert into documents (id, kind, source, object_key, content_type, size_bytes, sha256) "
    "values (:x, 'report', 'his', current_tenant_id()::text || '/reports/' || cast(:x as text), "
    "'application/pdf', 2048, sha256('report'))",
    "prescription_templates": "insert into prescription_templates (owner_kind, name) "
    "values ('tenant', 'Fever')",
    "partner_pharmacies": "insert into partner_pharmacies (name, delivery_channel, delivery_address) "
    "values ('Care Pharmacy', 'email', 'orders@pharmacy.example')",
    "result_hold_rules": "insert into result_hold_rules (match_kind, match_value) "
    "values ('category', 'biopsy')",
    "teleconsults": "insert into teleconsults (id, appointment_id, patient_id, doctor_id, room_name) "
    "values (:x, :x, :x, :x, 'room-1')",
    "teleconsult_events": "insert into teleconsult_events (teleconsult_id, event, participant_kind, "
    "occurred_at) values (:x, 'joined', 'patient', now())",
    "prescriptions": "insert into prescriptions (id, reference, patient_id, doctor_id, branch_id, "
    "signature_tier) values (:x, 'RX-1', :x, :x, :x, 'esign')",
    "prescription_lines": "insert into prescription_lines (prescription_id, line_no, generic_name, dose, "
    "frequency_code) values (:x, 1, 'Paracetamol', '500 mg', 'tds')",
    "prescription_signatures": "insert into prescription_signatures (prescription_id, signer_staff_user_id, "
    "signer_doctor_id, tier, reauthenticated_at, content_sha256, signature) "
    "values (:x, :x, :x, 'esign', now(), sha256('RX-1'), 'signed')",
    "reports": "insert into reports (patient_id, branch_id, source, category, title_ct, enc_key_version, "
    "document_id) values (:x, :x, 'lis', 'lab', 'sealed', 1, :x)",
    "document_deliveries": "insert into document_deliveries (document_id, patient_id, recipient_kind, "
    "account_holder_id, channel, delivery_mode) values (:x, :x, 'account_holder', :x, 'whatsapp', 'pdf')",
    "journey_templates": "insert into journey_templates (id, code, name, trigger, version_no, steps_doc, "
    "rules_doc, response_targets_doc) "
    "values (:x, 'knee_care', 'Knee care', 'discharge', 1, '{}', '{}', '{}')",
    "journeys": "insert into journeys (id, journey_template_id, patient_id, account_holder_id, source, "
    "consent_record_id, locale) values (:x, :x, :x, :x, 'discharge', :x, 'hi')",
    "journey_steps": "insert into journey_steps (id, journey_id, step_no, kind, due_at) "
    "values (:x, :x, 1, 'check_in', now())",
    "journey_flags": "insert into journey_flags (journey_id, journey_step_id, patient_id, severity, "
    "rule_code, "
    "respond_by) values (:x, :x, :x, 'red', 'high_fever', now())",
}
APPEND_ONLY = {"teleconsult_events", "prescription_signatures"}
# The four earlier columns that 0024 points at documents, with the rows that hold them.
HOLDERS = {
    table: OPERATIONS_ROWS[table]
    for table in ("rights_requests", "erasure_jobs", "referral_partners", "referrals")
} | {
    "voice_accounts": "insert into channel_accounts (channel, provider, external_account_id) "
    "values ('voice', 'exotel', 'voice-' || cast(:x as text))",
    "messages": "insert into messages (id, conversation_id, direction, sender_kind, kind, status, "
    "body_purge_after) values (:x, :x, 'inbound', 'patient', 'text', 'received', now())",
}
# The four earlier columns that 0024 points at documents. Only a voice number keeps DLT evidence.
DOCUMENT_COLUMNS = {
    "channel_accounts": "dlt_evidence_document_id = {} where channel = 'voice'",
    "messages": "media_document_id = {}",
    "erasure_jobs": "certificate_document_id = {}",
    "referrals": "letter_document_id = {}",
}


def pointing(document: str) -> dict[str, str]:
    return {
        table: f"update {table} set " + change.format(document)  # noqa: S608  # constants
        for table, change in DOCUMENT_COLUMNS.items()
    }


async def add_partitions(engine: AsyncEngine, schema: str, tenant: uuid.UUID) -> None:
    async with schema_tx(engine, schema, tenant) as conn:
        await conn.execute(text("select create_tenant_partitions(:tenant)"), {"tenant": tenant})


async def test_the_care_tables_keep_tenants_apart_and_documents_are_keys(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """As the app role: the same references in two tenants, and no way from one to the other."""
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    ids = {TENANT_1_ID: uuid.uuid7(), TENANT_B_ID: uuid.uuid7()}
    for tenant_id, x in ids.items():
        await add_partitions(migrator_engine, schema, tenant_id)
        async with schema_tx(test_engine, schema, tenant_id) as conn:
            assert await run_each(conn, with_id({**PARENTS, **ROWS, **HOLDERS}, x)) == every(
                {**PARENTS, **ROWS, **HOLDERS}, 1
            )

    mutable = [table for table in ROWS if table not in APPEND_ONLY]
    report = await isolation_of(test_engine, schema, mutable, me=TENANT_B_ID, other=TENANT_1_ID)
    assert report == dict.fromkeys(mutable, ISOLATED)

    own = {table: f"select from {table}" for table in APPEND_ONLY}
    inserts = {table: f"insert into {table} (tenant_id) values ('{TENANT_1_ID}')" for table in ROWS}  # noqa: S608  # constants
    async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
        assert codes(await run_each(conn, inserts)) == every(ROWS, "42501")
        assert await run_each(conn, own) == every(APPEND_ONLY, 1)
        # Rule M-15: the earlier columns now take the tenant's own document only.
        assert codes(await run_each(conn, pointing("gen_random_uuid()"))) == every(DOCUMENT_COLUMNS, "23503")
        assert codes(await run_each(conn, pointing(f"'{ids[TENANT_1_ID]}'"))) == every(
            DOCUMENT_COLUMNS, "23503"
        )
        assert await run_each(conn, pointing(f"'{ids[TENANT_B_ID]}'")) == every(DOCUMENT_COLUMNS, 1)
    for engine, message in (
        (test_engine, "permission denied for table {}"),
        (migrator_engine, "{} is append-only"),
    ):
        async with schema_tx(engine, schema, TENANT_B_ID) as conn:
            for changes in (updating(APPEND_ONLY), deleting(APPEND_ONLY)):
                assert await run_each(conn, changes) == every(APPEND_ONLY, f"42501 {message}")


SIGNING = "23514 every line is checked and signed before the prescription"
SIGNED_LINES = "23514 the lines of a signed or cancelled prescription do not change"
SIGNED = "23514 a signed prescription only moves on to issued or cancelled"
KEPT = "23514 a signed or cancelled prescription is kept"


async def test_a_prescription_is_signed_line_by_line_and_then_only_issued_or_cancelled(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """prescriptions_sign_guard and prescription_lines_sign_guard (E15-S02, E15-S03, E15-S10)."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    rx = "update prescriptions set "
    steps = {
        "born signed": "insert into prescriptions (reference, patient_id, doctor_id, branch_id, "
        "signature_tier, "
        "status, verification_code) values ('RX-2', :x, :x, :x, 'esign', 'signed', 'VERIFY-0002')",
        "sign before the lines": rx + "status = 'signed', verification_code = 'VERIFY-0001'",
        "check one line": "update prescription_lines set checked_at = now() where line_no = 1",
        "sign one line unchecked": "update prescription_lines set signed_at = now() where line_no = 2",
        "sign with a line unsigned": rx + "status = 'signed', verification_code = 'VERIFY-0001'",
        "check and sign the lines": "update prescription_lines set checked_at = now(), signed_at = now()",
        "sign": rx + "status = 'signed', verification_code = 'VERIFY-0001'",
        "change a signed line": "update prescription_lines set dose = '650 mg' where line_no = 1",
        "add a line": "insert into prescription_lines (prescription_id, line_no, generic_name, dose, "
        "frequency_code) values (:x, 3, 'Ibuprofen', '400 mg', 'bd')",
        "remove a line": "delete from prescription_lines where line_no = 2",
        "change the content": rx + "reference = 'RX-9'",
        "back to draft": rx + "status = 'draft'",
        "delete it": "delete from prescriptions",
        "write back to the HIS": rx + "his_writeback_status = 'done', abha_linked_at = now()",
        "issue": rx + "status = 'issued', pdf_document_id = :x, issued_at = now()",
        "move the issue time": rx + "issued_at = issued_at + interval '1 minute'",
        "cancel": rx
        + "status = 'cancelled', cancelled_at = now(), cancelled_by = :x, cancelled_reason = 'Typo'",
        "change the cancellation": rx + "cancelled_reason = 'Other'",
        "reissue": rx + "status = 'issued'",
    }
    async with schema_tx(test_engine, schema, TENANT_1_ID) as conn:
        parents = {**PARENTS, **{table: ROWS[table] for table in ("documents", "prescriptions")}}
        assert await run_each(conn, with_id(parents, x)) == every(parents, 1)
        second = ROWS["prescription_lines"].replace(
            "1, 'Paracetamol', '500 mg', 'tds'", "2, 'Cetirizine', '10 mg', 'od'"
        )
        lines = {"first line": ROWS["prescription_lines"], "second line": second}
        assert await run_each(conn, with_id(lines, x)) == every(lines, 1)
        outcome = await run_each(conn, with_id(steps, x))
    assert {
        name: value if isinstance(value, int) else value.split(" (")[0] for name, value in outcome.items()
    } == {
        "born signed": "23514 a prescription is written as a draft and signed afterwards",
        "sign before the lines": SIGNING,
        "check one line": 1,
        "sign one line unchecked": '23514 new row for relation "prescription_lines" violates check '
        'constraint "ck_prescription_lines_signed"',
        "sign with a line unsigned": SIGNING,
        "check and sign the lines": 2,
        "sign": 1,
        "change a signed line": SIGNED_LINES,
        "add a line": SIGNED_LINES,
        "remove a line": SIGNED_LINES,
        "change the content": SIGNED,
        "back to draft": SIGNED,
        "delete it": KEPT,
        "write back to the HIS": 1,
        "issue": 1,
        "move the issue time": SIGNED,
        "cancel": 1,
        "change the cancellation": SIGNED,
        "reissue": SIGNED,
    }
    # The owner is held to the same rules.
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        changes = {"delete": "delete from prescriptions", "lines": "delete from prescription_lines"}
        assert await run_each(conn, changes) == {"delete": KEPT, "lines": SIGNED_LINES}


async def test_round_trip_refuses_to_drop_care_rows_and_to_add_a_key_that_points_nowhere(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """Rules M-12 and M-15, through the key of the partitioned messages table that 0024 adds valid."""
    schema, x = settings.db_test_schema, uuid.uuid7()
    at_head = await schema_objects(settings, schema)
    await add_partitions(migrator_engine, schema, TENANT_1_ID)
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        rows = {**PARENTS, **ROWS, **HOLDERS}
        assert await run_each(conn, with_id(rows, x)) == every(rows, 1)
        assert await run_each(conn, with_id({"messages": pointing(":x")["messages"]}, x)) == {"messages": 1}
    before = await phase1_rows(migrator_engine, schema)
    try:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "downgrade", "0023")
        assert "0024 downgrade refused: rows" in caught.value.stderr
        run_alembic(settings, "-x", "allow_data_loss=0024", "downgrade", "0023")
        await reset_engines(migrator_engine, test_engine)
        # documents is gone, so the message's document is nowhere: 0024 stops at that key.
        with pytest.raises(subprocess.CalledProcessError) as caught:
            run_alembic(settings, "upgrade", "head")
        assert "0024 upgrade stopped at 'added fk_messages_media_document_id' (SQLSTATE 23503)" in (
            caught.value.stderr
        )
        assert str(x) not in caught.value.stderr + caught.value.stdout
        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            await conn.execute(text("update messages set media_document_id = null"))
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
        assert await schema_objects(settings, schema) == at_head
        assert await phase1_rows(migrator_engine, schema) == before
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
