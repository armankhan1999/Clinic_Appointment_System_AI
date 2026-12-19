"""Tenant revisions 0017 to 0023: scheduling, assistant, knowledge, compliance and engagement tables (data LLD
3.6, 3.8, 3.9, 3.13, 3.14, 4.1; E09, E14, E15, E19 to E21).

What every table must have (columns, keys, checks, forced policies) is in test_schema_matches_models.py, and
the double-booking guard is in test_slot_guard.py. All names and numbers here are synthetic.
"""

import subprocess
import uuid
from collections.abc import Mapping
from itertools import pairwise

import pytest
from rollback_proof import schema_objects
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import Settings
from clinic.engagement.infra.models import Referral, ReferralPartner
from clinic.shared.tenancy import TENANT_1_ID

from .conftest import run_alembic
from .isolation import ISOLATED, isolation_of
from .test_identity_tables import add_tenant_b, phase1_rows
from .test_tenant_foundation import TENANT_B_ID, reset_engines, schema_tx
from .test_tenant_policies import deleting, every, run_each, updating

# One row per table, parents first. A tenant's rows share one id, so each reference names it.
PARENTS = {
    "branches": "insert into branches (id, code, name, kind, address, city, state_code, pincode, phone) "
    "values (:x, 'north', 'North', 'hospital', '1 North Road', 'Bengaluru', 'KA', '560001', '+12025550100')",
    "staff_users": "insert into staff_users (id, email, display_name) values "
    "(:x, 'lead@hospital.example', 'Lead')",
    "roles": "insert into roles (id, code, name) values (:x, 'front_desk', 'Front desk')",
    "doctors": "insert into doctors (id, name, specialty) values (:x, 'Dr. Iyer', 'General Physician')",
    "patients": "insert into patients (id, phone, full_name, consent_at, consent_source, registered_via) "
    "values (:x, '+919900000001', 'Asha Verma', now(), 'telegram', 'bot')",
    "account_holders": "insert into account_holders (id, phone_ct, phone_bidx, phone_last4, enc_key_version, "
    "bidx_key_version) values (:x, 'sealed', sha256(uuid_send(:x)), '0001', 1, 1)",
    "channel_accounts": "insert into channel_accounts (id, channel, provider, external_account_id) "
    "values (:x, 'whatsapp', 'meta_whatsapp_cloud', cast(cast(:x as uuid) as text))",
    "conversations": "insert into conversations (id, channel_account_id, channel, external_thread_key_ct, "
    "external_thread_key_bidx, enc_key_version, bidx_key_version) "
    "values (:x, :x, 'whatsapp', 'sealed', sha256(uuid_send(:x)), 1, 1)",
    "appointments": "insert into appointments (id, patient_id, doctor_id, branch_id, start_time, end_time, "
    "source) values (:x, :x, :x, :x, '2031-01-06 04:00+00', '2031-01-06 04:15+00', 'bot')",
    "audit_log": "insert into audit_log (actor_type, actor_id, action, result) "
    "values ('system', 'test', 'test.write', 'OK')",
}
ROWS = {
    "slot_holds": "insert into slot_holds (id, branch_id, doctor_id, start_time, end_time, kind, expires_at, "
    "idempotency_key) values (:x, :x, :x, '2031-01-07 04:00+00', '2031-01-07 04:15+00', 'waitlist', now(), "
    "'hold-1')",
    "his_slots": "insert into his_slots (connector_id, branch_id, doctor_id, start_time, end_time) "
    "values (:x, :x, :x, '2031-01-07 04:00+00', '2031-01-07 04:15+00')",
    "queue_tokens": "insert into queue_tokens (id, branch_id, patient_id, service_date, token_label, "
    "sequence_no, kind, arrived_opd_at) values (:x, :x, :x, '2031-01-06', 'A-1', 1, 'walk_in', now())",
    "queue_events": "insert into queue_events (queue_token_id, event, actor) values (:x, 'arrived', 'desk')",
    "doctor_delays": "insert into doctor_delays (doctor_id, branch_id, service_date, delay_minutes, "
    "reason_code, announced_by) values (:x, :x, '2031-01-06', 20, 'surgery', :x)",
    "waitlist_entries": "insert into waitlist_entries (id, patient_id, account_holder_id, branch_id, "
    "doctor_id, earliest_date, latest_date) values (:x, :x, :x, :x, :x, '2031-01-06', '2031-01-10')",
    "waitlist_offers": "insert into waitlist_offers (waitlist_entry_id, slot_hold_id, batch_no, expires_at) "
    "values (:x, :x, 1, now())",
    "no_show_scores": "insert into no_show_scores (appointment_id, model_version, score, band) "
    "values (:x, '2031-01', 0.25, 'low')",
    "display_devices": "insert into display_devices (branch_id, name) values (:x, 'Lobby')",
    "agent_runs": "insert into agent_runs (id, conversation_id, thread_id, graph_name, model) "
    "values (:x, :x, 'thread-1', 'booking', 'model')",
    "agent_interrupts": "insert into agent_interrupts (agent_run_id, thread_id, kind, expires_at) "
    "values (:x, 'thread-1', 'identity_check', now())",
    "ai_usage": "insert into ai_usage (agent_run_id, purpose, model, price_table_version) "
    "values (:x, 'chat', 'model', '2031-01')",
    "prediction_models": "insert into prediction_models (kind, model_version, trained_at, training_rows, "
    "artifact_object_key) values ('opd_eta', '2031-01', now(), 1000, 'models/opd_eta')",
    "reply_drafts": "insert into reply_drafts (conversation_id, draft_ct, enc_key_version) "
    "values (:x, 'sealed', 1)",
    "knowledge_documents": "insert into knowledge_documents (id, doc_code, title, category, audience, "
    "owner_staff_user_id) values (:x, 'SOP-1', 'Fire drill', 'sop', 'staff', :x)",
    "knowledge_document_versions": "insert into knowledge_document_versions (id, document_id, version_no, "
    "source_object_key, content_sha256, author_id) "
    "values (:x, :x, 1, 'documents/sop-1', sha256('SOP'), :x)",
    "knowledge_chunks": "insert into knowledge_chunks (document_version_id, chunk_no, audience, locale, "
    "content, token_count) values (:x, 0, 'staff', 'en', 'Leave by the north stairs.', 6)",
    "knowledge_acknowledgements": "insert into knowledge_acknowledgements (document_version_id, "
    "staff_user_id) values (:x, :x)",
    "knowledge_assignments": "insert into knowledge_assignments (document_id, role_id) values (:x, :x)",
    "knowledge_gaps": "insert into knowledge_gaps (question_redacted, locale, channel) "
    "values ('Is there parking?', 'en', 'whatsapp')",
    "knowledge_questions": "insert into knowledge_questions (asked_by, question_redacted, routed_to, "
    "respond_by) values (:x, 'Which form?', :x, now())",
    "answer_feedback": "insert into answer_feedback (agent_run_id, staff_user_id, helpful) "
    "values (:x, :x, true)",
    "privacy_contacts": "insert into privacy_contacts (role, name, email) "
    "values ('dpo', 'Data Officer', 'dpo@hospital.example')",
    "rights_requests": "insert into rights_requests (id, reference, kind, channel, due_at, target_at) "
    "values (:x, 'RR-1', 'erasure', 'web', now(), now())",
    "rights_request_events": "insert into rights_request_events (rights_request_id, event, actor) "
    "values (:x, 'received', 'patient')",
    "legal_holds": "insert into legal_holds (scope, patient_id, reason, placed_by) "
    "values ('patient', :x, 'Court order', :x)",
    "retention_policies": "insert into retention_policies (data_category, retention_class_code, period_days) "
    "values ('transcripts', 'R2', 180)",
    "retention_runs": "insert into retention_runs (kind) values ('dry_run')",
    "erasure_jobs": "insert into erasure_jobs (id, rights_request_id, patient_id, approved_by) "
    "values (:x, :x, :x, :x)",
    "erasure_steps": "insert into erasure_steps (erasure_job_id, step) values (:x, 'db_rows')",
    "breach_incidents": "insert into breach_incidents (reference, became_aware_at, category, description, "
    "certin_due_at, board_due_at, owner_staff_user_id) values ('BR-1', now(), 'lost_device', 'A laptop', "
    "now() + interval '6 hours', now() + interval '72 hours', :x)",
    "redaction_counts": "insert into redaction_counts (count_date, entity_type, surface) "
    "values ('2031-01-06', 'PHONE_NUMBER', 'trace')",
    "surveys": "insert into surveys (id, version_no, questions_doc) values (:x, 1, '{}')",
    "survey_invitations": "insert into survey_invitations (id, survey_id, appointment_id, patient_id, "
    "account_holder_id, token_hash, expires_at) values (:x, :x, :x, :x, :x, sha256(uuid_send(:x)), now())",
    "survey_responses": "insert into survey_responses (id, survey_invitation_id, appointment_id, branch_id, "
    "doctor_id, nps) values (:x, :x, :x, :x, :x, 9)",
    "survey_response_exclusions": "insert into survey_response_exclusions (survey_response_id, reason, "
    "excluded_by) values (:x, 'abuse', :x)",
    "capa_actions": "insert into capa_actions (id, reference, title, kind, owner_staff_user_id, due_date) "
    "values (:x, 'CA-1', 'Add a second counter', 'corrective', :x, '2031-02-01')",
    "complaints": "insert into complaints (id, reference, channel, category, description_ct, "
    "enc_key_version, acknowledge_by, resolve_by) values (:x, 'CP-1', 'desk', 'waiting_time', "
    "'sealed', 1, now(), now())",
    "complaint_events": "insert into complaint_events (complaint_id, event, actor) "
    "values (:x, 'created', 'desk')",
    "complaint_tag_agreement": "insert into complaint_tag_agreement (period_month, model, prompt_version, n) "
    "values ('2031-01-01', 'model', 'v1', 100)",
    "enquiries": "insert into enquiries (id, reference, account_holder_id, source) "
    "values (:x, 'EQ-1', :x, 'website')",
    "enquiry_links": "insert into enquiry_links (enquiry_id, conversation_id) values (:x, :x)",
    "referral_partners": "insert into referral_partners (id, kind, name) values (:x, 'clinic', 'Sunrise')",
    "referrals": "insert into referrals (reference, referral_partner_id, to_branch_id) "
    "values ('RF-1', :x, :x)",
}
# The app role reads the chain; only the maintenance job writes it.
CHAIN = {
    "audit_chain": "insert into audit_chain (chain_seq, audit_log_id, prev_hash, row_hash) "
    "select 1, max(id), sha256('0'), sha256('1') from audit_log"
}
APPEND_ONLY = {
    "queue_events", "no_show_scores", "ai_usage", "knowledge_acknowledgements", "answer_feedback",
    "rights_request_events", "survey_responses", "survey_response_exclusions", "complaint_events",
    "audit_chain",
}  # fmt: skip
TABLES = {**ROWS, **CHAIN}
# What a downgrade to the revision before each one counts, newest first.
REVISIONS = ("0023", "0022", "0021", "0020", "0019", "0018", "0017", "0016")


def with_id(rows: Mapping[str, str], x: uuid.UUID) -> dict[str, str]:
    return {table: statement.replace(":x", f"'{x}'::uuid") for table, statement in rows.items()}


def codes(outcome: Mapping[str, int | str]) -> dict[str, int | str]:
    """Rows touched, or the SQLSTATE that refused the statement."""
    return {name: value if isinstance(value, int) else value[:5] for name, value in outcome.items()}


async def test_the_new_tables_keep_tenants_apart(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """As the app role: the same references and labels in two tenants, and no way from one to the other."""
    schema = settings.db_test_schema
    await add_tenant_b(migrator_engine, schema)
    ids = {TENANT_1_ID: uuid.uuid7(), TENANT_B_ID: uuid.uuid7()}
    for tenant_id, x in ids.items():
        async with schema_tx(migrator_engine, schema, tenant_id) as conn:
            await conn.execute(text("select create_tenant_partitions(:tenant)"), {"tenant": tenant_id})
        async with schema_tx(test_engine, schema, tenant_id) as conn:
            written = await run_each(conn, with_id({**PARENTS, **ROWS, **CHAIN}, x))
        assert written == {
            **every({**PARENTS, **ROWS}, 1), **every(CHAIN, "42501 permission denied for table {}")
        }  # fmt: skip
        async with schema_tx(migrator_engine, schema, tenant_id) as conn:
            assert await run_each(conn, with_id(CHAIN, x)) == every(CHAIN, 1)

    mutable = [table for table in TABLES if table not in APPEND_ONLY]
    report = await isolation_of(test_engine, schema, mutable, me=TENANT_B_ID, other=TENANT_1_ID)
    assert report == dict.fromkeys(mutable, ISOLATED)

    own = {table: f"select from {table}" for table in APPEND_ONLY}
    reads = {table: f"{select} where tenant_id = '{TENANT_1_ID}'" for table, select in own.items()}
    inserts = {table: f"insert into {table} (tenant_id) values ('{TENANT_1_ID}')" for table in TABLES}  # noqa: S608  # constants
    others = {
        # A key of the other tenant is no key here, and a partition takes no direct access.
        "borrowed key": "insert into complaint_events (complaint_id, event, actor) "  # noqa: S608  # constants
        f"values ('{ids[TENANT_1_ID]}', 'note', 'desk')",
        "partition": f"select from knowledge_chunks_{TENANT_B_ID.hex}",
    }
    async with schema_tx(test_engine, schema, TENANT_B_ID) as conn:
        assert codes(await run_each(conn, inserts)) == every(TABLES, "42501")
        assert codes(await run_each(conn, others)) == {"borrowed key": "23503", "partition": "42501"}
        assert await run_each(conn, own) == every(APPEND_ONLY, 1)
        assert await run_each(conn, reads) == every(APPEND_ONLY, 0)
    async with schema_tx(test_engine, schema) as conn:
        assert codes(await run_each(conn, own)) == every(APPEND_ONLY, "42501")
    # No privilege for the app role, and a trigger for the owner.
    for engine, message in (
        (test_engine, "permission denied for table {}"),
        (migrator_engine, "{} is append-only"),
    ):
        async with schema_tx(engine, schema, TENANT_B_ID) as conn:
            for changes in (updating(APPEND_ONLY), deleting(APPEND_ONLY)):
                assert await run_each(conn, changes) == every(APPEND_ONLY, f"42501 {message}")


async def test_an_answer_exists_once_per_branch_and_language(
    settings: Settings, clean_db: None, test_engine: AsyncEngine
) -> None:
    """Revision 0021: no branch means every branch, and is a value of the key like any other (E09)."""
    answer = "insert into clinic_info (topic, answer, branch_id, locale) values ('parking', 'Yes', {}, '{}')"
    scopes = {"every branch": ("null", "en"), "in Hindi": ("null", "hi"), "one branch": (":x", "en")}
    rows = with_id({name: answer.format(*scope) for name, scope in scopes.items()}, x := uuid.uuid7())
    async with schema_tx(test_engine, settings.db_test_schema, TENANT_1_ID) as conn:
        await run_each(conn, with_id({"branches": PARENTS["branches"]}, x))
        assert await run_each(conn, rows) == every(rows, 1)
        assert codes(await run_each(conn, rows)) == every(rows, "23505")


def test_referrals_hold_no_commission() -> None:
    """Paying for referrals is banned (NMC 2002 regulation 6.4; E21-S05): no column could record one."""
    names = [column.name for model in (ReferralPartner, Referral) for column in model.__table__.columns]
    assert [name for name in names if any(w in name for w in ("commission", "fee", "payout", "paise"))] == []


async def test_round_trip_keeps_phase1_rows_and_refuses_to_drop_new_ones(
    settings: Settings, clean_db: None, migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    schema, x = settings.db_test_schema, uuid.uuid7()
    old = {
        table: PARENTS[table]
        for table in ("branches", "staff_users", "doctors", "patients", "appointments", "audit_log")
    } | {
        "clinic_info": "insert into clinic_info (topic, answer) values ('parking', 'In the basement')",
        "reminders": "insert into reminders (appointment_id, type) values (:x, '24h')",
    }
    new = {table: row for table, row in {**PARENTS, **TABLES}.items() if table not in old} | {
        "clinic_info": "update clinic_info set locale = 'hi'"
    }
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        assert await run_each(conn, with_id(old, x)) == every(old, 1)
    before = await phase1_rows(migrator_engine, schema)
    try:
        run_alembic(settings, "downgrade", "0016")
        at_0016 = await schema_objects(settings, schema)
        await reset_engines(migrator_engine, test_engine)
        assert await phase1_rows(migrator_engine, schema) == before
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
        assert await phase1_rows(migrator_engine, schema) == before

        async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
            assert await run_each(conn, with_id(new, x)) == every(new, 1)
            # What an upgrade interrupted inside 0023 leaves: the downgrade must not take it for its own.
            await conn.execute(
                text("alter table reminders add constraint ck_reminders_type_next check (true)")
            )
        for revision, target in pairwise(REVISIONS):
            if revision != "0018":  # its own refusal is in test_slot_guard.py
                with pytest.raises(subprocess.CalledProcessError) as caught:
                    run_alembic(settings, "downgrade", target)
                assert f"{revision} downgrade refused: rows" in caught.value.stderr
                assert "hospital.example" not in caught.value.stderr + caught.value.stdout
            run_alembic(settings, "-x", f"allow_data_loss={revision}", "downgrade", target)
        assert await schema_objects(settings, schema) == at_0016
        await reset_engines(migrator_engine, test_engine)
        assert await phase1_rows(migrator_engine, schema) == before
    finally:
        run_alembic(settings, "upgrade", "head")
        await reset_engines(migrator_engine, test_engine)
