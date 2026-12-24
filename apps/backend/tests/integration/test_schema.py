"""Database rules that must hold regardless of application code (BR-03, E2-S4-AC2, E7-S2, D-20)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import (
    BigInteger,
    Column,
    Integer,
    MetaData,
    Table,
    func,
    literal,
    select,
    text,
    update,
)
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.schema import CreateTable

from clinic.config import Settings
from clinic.db.models import AuditLog, HandoffTicket, Patient, Reminder
from clinic.shared.tenancy import TENANT_1_ID

from .factories import future_slot, make_appointment, make_doctor, make_patient
from .test_schema_matches_models import schema_differences

EXPECTED_TABLES = {
    "clinic_settings", "staff_users", "staff_sessions", "doctors", "doctor_schedules", "doctor_leaves",
    "patients", "appointments", "reminders", "notifications", "handoff_tickets", "emergency_alerts",
    "clinic_info", "audit_log", "login_failures",
    # Revision 0004: the tenant root, its counters and the shared kernel (data LLD 3.4, 3.17).
    "organisations", "tenant_counters", "outbox_events", "webhook_inbox", "consumed_events",
    "idempotency_keys", "scheduled_jobs", "dead_letters",
    # Revision 0010: identity (data LLD 3.3).
    "roles", "role_permissions", "memberships", "idp_group_mappings", "patient_sessions", "otp_challenges",
    "staff_invitations", "access_reviews", "access_review_items",
    # Revision 0011: org, settings and onboarding (data LLD 3.4), redaction patterns (3.15), eval cases (3.8).
    "branches", "departments", "branch_departments", "doctor_branches", "doctor_departments", "holidays",
    "fee_schedules", "branch_settings", "feature_switches", "tenant_branding", "translation_strings",
    "onboarding_checklists", "onboarding_imports", "tenant_identifier_patterns", "eval_cases",
    # Revisions 0012 to 0015: consent ledger, patients, channels, voice (data LLD 3.5, 3.7, 3.15).
    "notice_versions", "consent_records", "account_holders", "family_links",
    "person_identifiers", "abdm_transactions", "identity_verifications", "merge_candidates",
    "merge_decisions", "patient_change_requests", "abdm_counters", "scan_share_tokens",
    "work_queues", "work_queue_members", "channel_accounts", "message_templates",
    "conversations", "messages", "channel_opt_outs", "calls",
    "outbound_cli_flags", "call_transfers", "callbacks", "interaction_summaries",
    # Revision 0017: scheduling (data LLD 3.6).
    "slot_holds", "his_slots", "queue_tokens", "queue_events", "doctor_delays", "waitlist_entries",
    "waitlist_offers", "no_show_scores", "display_devices",
    # Revisions 0019 and 0020: assistant and knowledge (data LLD 3.8, 3.9).
    "agent_runs", "agent_interrupts", "ai_usage", "prediction_models", "reply_drafts",
    "knowledge_documents", "knowledge_document_versions", "knowledge_chunks",
    "knowledge_acknowledgements", "knowledge_assignments", "knowledge_gaps", "knowledge_questions",
    "answer_feedback",
    # Revisions 0022 and 0023: compliance and engagement (data LLD 3.15, 3.13).
    "privacy_contacts", "rights_requests", "rights_request_events", "legal_holds",
    "retention_policies", "retention_runs", "erasure_jobs", "erasure_steps", "breach_incidents",
    "audit_chain", "redaction_counts", "surveys", "survey_invitations", "survey_responses",
    "survey_response_exclusions", "capa_actions", "complaints", "complaint_events",
    "complaint_tag_agreement", "enquiries", "enquiry_links", "referral_partners", "referrals",
    # Revision 0024: care (data LLD 3.10).
    "documents", "prescription_templates", "partner_pharmacies", "result_hold_rules", "teleconsults",
    "teleconsult_events", "prescriptions", "prescription_lines", "prescription_signatures", "reports",
    "document_deliveries", "journey_templates", "journeys", "journey_steps", "journey_flags",
    # Revision 0025: payments and estimates (data LLD 3.12, 3.13).
    "payment_gateway_accounts", "payers", "tariffs", "estimates", "estimate_lines", "insurance_cases",
    "insurance_case_events", "insurance_case_documents", "payment_intents", "payments", "refunds",
    "payment_events", "settlements", "reconciliation_runs", "reconciliation_items", "payment_receipts",
    # Revision 0026: integration and analytics (data LLD 3.14, 3.16); the roll-ups are in the analytics
    # schema.
    "connectors", "connector_credentials", "connector_mappings", "sync_runs",
    "outbound_webhook_subscriptions", "outbound_webhook_deliveries", "kpi_targets", "branch_groups",
    "branch_group_members", "export_schedules", "export_recipients", "export_jobs",
    # Revision 0046: profile claims waiting out their dispute window (E06-S06).
    "profile_claims",
}  # fmt: skip

HOLDS_A_SLOT = ("pending_payment", "pending_his", "booked", "booked_pay_at_counter")

Factory = async_sessionmaker[AsyncSession]


def sqlstate(exc: DBAPIError) -> Any:
    return getattr(exc.orig, "sqlstate", None)


async def test_every_table_exists_with_row_level_security(
    settings: Settings, session_factory: Factory
) -> None:
    async with session_factory() as session:
        rows = await session.execute(
            text(
                "select c.relname, c.relrowsecurity from pg_class c "
                "join pg_namespace n on n.oid = c.relnamespace "
                "where n.nspname = :schema and c.relkind in ('r', 'p') and not c.relispartition "
                "and c.relname <> 'alembic_version'"
            ),
            {"schema": settings.db_test_schema},
        )
        found: dict[str, bool] = dict(rows.all())
    assert set(found) == EXPECTED_TABLES
    assert all(found.values()), {name for name, rls in found.items() if not rls}


async def test_patients_store_only_identity_consent_and_bookkeeping(
    settings: Settings, session_factory: Factory
) -> None:
    """NFR-06: name, phone and Telegram ID only; no column for symptoms or other health details."""
    async with session_factory() as session:
        rows = await session.execute(
            text(
                "select column_name from information_schema.columns "
                "where table_schema = :schema and table_name = 'patients'"
            ),
            {"schema": settings.db_test_schema},
        )
        columns = set(rows.scalars().all())
    assert columns == {
        "id", "telegram_user_id", "phone", "full_name",  # identity
        "consent_at", "consent_source", "registered_via",  # consent (E1-S3)
        "created_at", "updated_at", "deleted_at",  # bookkeeping and anonymisation (E1-S4)
        "tenant_id", "version",  # tenancy and row version (data LLD 1.2, 1.7; revision 0004)
        # Revision 0013: the encrypted number and what the duplicate check compares (data LLD 3.5).
        "phone_ct", "phone_bidx", "phone_last4", "enc_key_version", "bidx_key_version", "date_of_birth",
        "sex", "pincode", "name_phonetic", "name_translit", "preferred_locale", "record_group",
        "his_match_status", "abha_status", "merged_into_id", "merged_at", "consent_review_due_at",
        "created_by", "updated_by",
    }  # fmt: skip


async def test_partial_unique_index_on_booked_slots_exists(
    settings: Settings, session_factory: Factory
) -> None:
    async with session_factory() as session:
        indexdef = await session.scalar(
            text("select indexdef from pg_indexes where schemaname = :schema and indexname = :name"),
            {"schema": settings.db_test_schema, "name": "ux_appointments_slot_active"},
        )
    assert indexdef is not None
    assert "CREATE UNIQUE INDEX" in indexdef
    # Built by revision 0018 over every status that holds a slot (data LLD 4.7).
    assert "(tenant_id, doctor_id, start_time)" in indexdef
    for status in HOLDS_A_SLOT:
        assert f"'{status}'::text" in indexdef
    assert "(NOT is_overbook)" in indexdef


async def test_second_booking_for_same_doctor_and_start_is_rejected(session_factory: Factory) -> None:
    async with session_factory() as session:
        doctor = await make_doctor(session)
        first, second = await make_patient(session), await make_patient(session)
        await make_appointment(session, doctor=doctor, patient=first, start=future_slot())
        await session.commit()
    async with session_factory() as session:
        with pytest.raises(IntegrityError):
            await make_appointment(session, doctor=doctor, patient=second, start=future_slot())


async def test_cancelled_rows_do_not_block_the_slot(session_factory: Factory) -> None:
    async with session_factory() as session:
        doctor = await make_doctor(session)
        patient = await make_patient(session)
        await make_appointment(
            session, doctor=doctor, patient=patient, start=future_slot(), status="cancelled"
        )
        await make_appointment(
            session, doctor=doctor, patient=patient, start=future_slot(), status="cancelled"
        )
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot())
        await session.commit()


async def test_overlapping_booking_with_different_start_is_rejected(session_factory: Factory) -> None:
    async with session_factory() as session:
        doctor = await make_doctor(session)
        patient = await make_patient(session)
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        await session.commit()
    async with session_factory() as session:
        with pytest.raises(IntegrityError):
            await make_appointment(
                session, doctor=doctor, patient=patient, start=future_slot(9, 50), minutes=20
            )


async def test_back_to_back_bookings_are_allowed(session_factory: Factory) -> None:
    async with session_factory() as session:
        doctor = await make_doctor(session)
        patient = await make_patient(session)
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 15))
        await session.commit()


async def test_references_are_sequential_and_zero_padded(session_factory: Factory) -> None:
    async with session_factory() as session:
        doctor = await make_doctor(session)
        patient = await make_patient(session)
        first = await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(10, 0))
        second = await make_appointment(session, doctor=doctor, patient=patient, start=future_slot(11, 0))
        await session.commit()
        await session.refresh(first)
        await session.refresh(second)
    assert (first.ref, second.ref) == ("APT-000001", "APT-000002")


async def test_reference_format_keeps_growing_past_six_digits(
    settings: Settings, session_factory: Factory
) -> None:
    schema_functions = getattr(func, settings.db_test_schema)
    async with session_factory() as session:
        big = await session.scalar(
            select(schema_functions.format_appointment_ref(literal(1234567, BigInteger)))
        )
        small = await session.scalar(select(schema_functions.format_appointment_ref(literal(42, BigInteger))))
    assert (big, small) == ("APT-1234567", "APT-000042")


async def test_audit_log_grants_are_insert_and_select_only(
    settings: Settings, session_factory: Factory
) -> None:
    # Grants are checked directly: the append-only trigger raises the same SQLSTATE (42501), so a failing
    # UPDATE alone could not tell whether the REVOKE is in place.
    table = f"{settings.db_test_schema}.audit_log"
    async with session_factory() as session:
        rights = {
            privilege: await session.scalar(
                text("select has_table_privilege(current_user, :table, :privilege)"),
                {"table": table, "privilege": privilege},
            )
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
        }
    # INSERT is granted per column, all but id and ts (revision 0047; test_audit_chain checks the columns).
    assert rights == {"SELECT": True, "INSERT": False, "UPDATE": False, "DELETE": False, "TRUNCATE": False}


async def test_audit_log_trigger_blocks_changes_even_for_the_owner(
    session_factory: Factory, migrator_engine: AsyncEngine, settings: Settings
) -> None:
    async with session_factory() as session:
        session.add(AuditLog(actor_type="system", action="test.write", args_json={}, result="OK"))
        await session.commit()
    async with migrator_engine.connect() as conn:
        # The owner sees tenant 1's row only in its context (revision 0009), and the trigger needs a row.
        await conn.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": str(TENANT_1_ID)})
        with pytest.raises(DBAPIError, match="append-only"):
            await conn.execute(update(AuditLog).values(result="X"))


async def test_app_role_cannot_create_tables(settings: Settings, session_factory: Factory) -> None:
    async with session_factory() as session:
        with pytest.raises(DBAPIError) as caught:
            await session.execute(CreateTable(Table("intruder", MetaData(), Column("id", Integer))))
    assert sqlstate(caught.value) == "42501"


async def test_test_role_cannot_reach_the_dev_schema(settings: Settings, session_factory: Factory) -> None:
    async with session_factory() as session:
        allowed = await session.scalar(
            text("select has_schema_privilege(current_user, :schema, 'USAGE')"),
            {"schema": settings.db_schema},
        )
    assert allowed is False


async def test_patient_without_identity_is_rejected_unless_deleted(session_factory: Factory) -> None:
    async with session_factory() as session:
        session.add(Patient(registered_via="bot"))
        with pytest.raises(IntegrityError):
            await session.flush()
    async with session_factory() as session:
        session.add(Patient(registered_via="bot", full_name="Deleted patient", deleted_at=datetime.now(UTC)))
        await session.commit()


async def test_only_one_open_handoff_ticket_per_patient(session_factory: Factory) -> None:
    async with session_factory() as session:
        patient = await make_patient(session)
        ticket = HandoffTicket(patient_id=patient.id, reason="patient_requested")
        session.add(ticket)
        await session.commit()
    async with session_factory() as session:
        session.add(HandoffTicket(patient_id=patient.id, reason="agent_failed"))
        with pytest.raises(IntegrityError):
            await session.flush()
    async with session_factory() as session:
        stored = await session.get_one(HandoffTicket, ticket.id)
        stored.status = "resolved"
        stored.resolved_at = datetime.now(UTC)
        session.add(HandoffTicket(patient_id=patient.id, reason="agent_failed"))
        await session.commit()


async def test_one_reminder_per_appointment_and_type(session_factory: Factory) -> None:
    async with session_factory() as session:
        doctor = await make_doctor(session)
        patient = await make_patient(session)
        appointment = await make_appointment(
            session, doctor=doctor, patient=patient, start=datetime.now(UTC) + timedelta(days=2)
        )
        session.add(Reminder(appointment_id=appointment.id, type="24h"))
        await session.commit()
    async with session_factory() as session:
        session.add(Reminder(appointment_id=appointment.id, type="24h"))
        with pytest.raises(IntegrityError):
            await session.flush()


async def test_models_match_the_migrated_schema(settings: Settings, migrator_engine: AsyncEngine) -> None:
    async with migrator_engine.connect() as conn:
        await conn.execute(text(f'set search_path to "{settings.db_test_schema}"'))
        differences = await conn.run_sync(schema_differences)
    assert differences == []


async def test_every_definer_function_searches_pg_temp_last(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    """A SECURITY DEFINER function runs with its owner's rights, so its search_path must end with pg_temp:
    without it the caller's temporary schema is searched first and can shadow a table or operator (PostgreSQL
    manual, CREATE FUNCTION, "Writing SECURITY DEFINER Functions Safely"). The setting is read by name, since
    a function can carry others (lock_timeout) after it."""
    async with migrator_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select p.proname, p.proconfig from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                "where n.nspname = :schema and p.prosecdef"
            ),
            {"schema": settings.db_test_schema},
        )
        paths = {
            name: [
                setting.removeprefix("search_path=")
                for setting in config or []
                if setting.startswith("search_path=")
            ]
            for name, config in rows
        }
    assert {"ensure_partitions", "create_tenant_partitions", "prune_checkpoints"} <= set(paths)
    wrong = {
        name: path
        for name, path in paths.items()
        if len(path) != 1 or [part.strip() for part in path[0].split(",")][-1] != "pg_temp"
    }
    assert wrong == {}


async def test_reference_is_available_right_after_flush(session_factory: Factory) -> None:
    async with session_factory() as session:
        doctor = await make_doctor(session)
        patient = await make_patient(session)
        appointment = await make_appointment(session, doctor=doctor, patient=patient, start=future_slot())
        assert appointment.ref == "APT-000001"


async def test_deleted_patient_must_be_anonymised(session_factory: Factory) -> None:
    async with session_factory() as session:
        session.add(
            Patient(
                registered_via="bot",
                full_name="Deleted patient",
                phone="+12025550199",
                deleted_at=datetime.now(UTC),
            )
        )
        with pytest.raises(IntegrityError, match="ck_patients_deleted_anonymised"):
            await session.flush()
    async with session_factory() as session:
        session.add(
            Patient(
                registered_via="bot",
                full_name="Deleted patient",
                telegram_user_id=5,
                deleted_at=datetime.now(UTC),
            )
        )
        with pytest.raises(IntegrityError, match="ck_patients_deleted_anonymised"):
            await session.flush()
