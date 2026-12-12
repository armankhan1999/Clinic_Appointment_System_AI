"""Write ../notes-a.json from the rendered table index (tables.json) plus agent A's notes."""

import json
from pathlib import Path

SRC = Path(__file__).parent
idx = json.loads((SRC / "tables.json").read_text(encoding="utf-8"))
section_of = {t.split(".", 1)[1]: s for s, ts in idx["by_section"].items() for t in ts}
tables = [
    {"name": name, "schema": idx["schema"][name], "owner": owner, "section": section_of[name], "anchor": f"tbl-{name}"}
    for owner, names in idx["by_owner"].items()
    for name in names
]
tables.sort(key=lambda t: (int(t["section"].split("-")[1]), t["name"]))

notes = {
    "status": "final for agent A's scope (section 3); regenerate with src/render_s3.py then src/write_notes_a.py",
    "owner": "LLD-data agent A (section 3, parts 03-19)",
    "files": [f"part-{n:02d}.html" for n in range(3, 20)],
    "generator": "src/render_s3.py renders src/ctx-00.txt to ctx-09.txt into part-03 to part-19; src/validate_parts.py checks parts 01-19",
    "sources": [
        "apps/backend/src/clinic/db/models.py:174-182 (ux_appt_doctor_start_booked, status = 'booked' only)",
        "apps/backend/migrations/versions/0001_baseline.py:48-66, 68-81, 181-230, 232-272, 274-311, 313-349",
        "apps/backend/migrations/versions/0003_login_failures.py:37-46",
        "apps/backend/src/clinic/services/booking.py:31 (DOUBLE_BOOKING_CONSTRAINTS maps constraint names to slot taken)",
        "apps/backend/src/clinic/services/admin.py:340, :490 (constraint names matched in code)",
        "apps/backend/src/clinic/services/reminders.py:186 and services/staff_auth.py:227 (the only ON CONFLICT targets)",
        "apps/backend/.venv/Lib/site-packages/alembic/runtime/migration.py:274 (autocommit_block exists in the installed Alembic)",
        "Supabase dev project, queried 12 Dec 2026: PostgreSQL 17.11; date + time is datetime_pl (immutable); tsrange, daterange, hashtextextended immutable; pg_advisory_xact_lock volatile",
        "https://www.postgresql.org/docs/17/xfunc-volatility.html (VOLATILE functions take a fresh snapshot per query), fetched 12 Dec 2026",
        "https://raw.githubusercontent.com/langchain-ai/langgraph/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/base.py (MIGRATIONS 0-9, table columns), fetched 12 Dec 2026",
        "research/cloud-aws-vertex.md:549-559 (text-embedding-005: English and code, up to 768 dimensions, only India-committed embedding model)",
        "research/data-ai-infra.md:110-111 (halfvec HNSW up to 4,000 dimensions)",
        "DESIGN-BRIEF.md sections 5-8, 10, 11; KNOWN-CONFLICTS.md items 1, 2, 3, 5, 10",
        "backlog/part-a.json, part-b.json, part-c.json (acceptance criteria cited by story ID in each table spec)",
        "lld/backend/part-01.html (context table ownership), part-10 to part-19 (8.1, 8.5 job list, 9.2, 9.6, 9.10, 9.11, 9.13), notes-a.json open_conflicts",
        "lld/frontend/meta.json (tables, FE-04a, decision list), part-07 and part-10 (sequences 13.3, 13.9, 13.10)",
        "hld/part-25.html ADR-230; HLD 8.8 partitioning statement",
    ],
    "not_verified": [
        "A materialized view cannot carry an RLS policy (basis for analytics roll-up tables instead of materialized views, 3.16); check in the isolation suite",
        "The slot-guard trigger pair (appointments_slot_guard, slot_holds_guard) until the two-session concurrency test passes",
        "Row count of clinic.appointments at cut-over, and so the ACCESS EXCLUSIVE lock time of revision 0018 step 3 (exclusion constraint has no CONCURRENTLY form)",
        "LangGraph checkpoint DDL matches the version that will be pinned (repo pins no LangGraph package yet; main branch read 12 Dec 2026)",
        "Whether the LangGraph encrypted serializer can be used for checkpoints",
        "Whether an HNSW index declared on a partitioned parent cascades to partitions (the definer function creates them per partition)",
        "Dimension of the self-hosted multilingual embedding model (ADR-230); text-embedding-005 is 768",
        "NABH KPI 23 exact definition (the backlog defines it through diagnostic-start events)",
        "SAC code for SaaS invoices, invoice number length limit, full GSTIN structure check, TDS rate and section mapping",
        "Legal sufficiency of each prescription signature tier; telemedicine drug-list category values",
        "Settlement-report API coverage for Cashfree and PayU",
        "Postgres 18 native UUIDv7 default (only if a cluster runs Postgres 18)",
        "Drug master source and licence (drug_master); SNOMED CT, ICD-10 and LOINC licences for India (code_system_versions)",
        "Current Vertex AI prices at asia-south1 for provider_rate_cards",
        "TRAI wording of the 5-flags-in-10-days outbound suspension (channel_accounts.outbound_suspended_at)",
        "inbox_items first-page latency at 500 open items (EXPLAIN on seeded data); the security_invoker view behaviour under FORCE RLS in the isolation suite",
        "Whether timezone(text, timestamptz) in ck_usage_rollups_hour is accepted as written; check on the dev project",
    ],
    "tables": tables,
    "table_count": len(tables),
    "aliases": {
        "agent_checkpoints": "checkpoints", "persons": "patients", "mpi_match_candidates": "merge_candidates",
        "role_assignments": "memberships", "staff_memberships": "memberships", "tenant_settings": "clinic_settings",
        "tenant_texts": "translation_strings", "kb_documents": "knowledge_documents",
        "kb_document_versions": "knowledge_document_versions", "fee_items": "fee_schedules", "voice_calls": "calls",
        "prescription_items": "prescription_lines", "connector_runs": "sync_runs", "consent_events": "consent_records",
        "outbox": "outbox_events", "patient_identifiers": "person_identifiers", "integration_dead_letters": "dead_letters",
    },
    "aliases_note": "Each alias has its own anchor tbl-<alias> in section 3.18 pointing at the canonical table; no table is created under an alias. The backlog's facilities/facility_id for a branch maps to branches/branch_id; platform.facilities is a real table (the billing mirror).",
    "appointment_status_enum": {
        "slot_occupying": ["pending_payment", "pending_his", "booked", "booked_pay_at_counter"],
        "not_occupying": ["completed", "no_show", "cancelled", "hold_expired", "his_rejected"],
        "check_constraint": "ck_appointments_status CHECK (status IN ('pending_payment','pending_his','booked','booked_pay_at_counter','completed','no_show','cancelled','hold_expired','his_rejected'))",
        "his_sync_status": ["not_applicable", "hold_requested", "held", "confirm_requested", "confirmed", "release_pending", "released", "failed"],
        "holds_without_a_status": "An HIS hold is pending_his plus a slot_holds row of kind 'his'; a pay-to-confirm hold is pending_payment plus kind 'payment'; a waitlist hold has no appointment until an offer is accepted and is a slot_holds row of kind 'waitlist' with status 'active'",
        "frontend_13_9_mapping": {"confirming": "pending_his with his_sync_status = 'confirm_requested'", "failed": "his_rejected", "his_rejected": "his_rejected"},
        "guard": "ux_appointments_slot_active (tenant_id, doctor_id, start_time) WHERE status IN the four slot-occupying statuses AND NOT is_overbook, built CONCURRENTLY in 0018 before ux_appt_doctor_start_booked is dropped; ex_appointments_no_overlap the same predicate; downgrade rebuilds the old guard first and refuses while rows use a Phase 2 status",
    },
    "retention_classes_used": ["RC-AI", "RC-AUDIT", "RC-BOOK", "RC-CFG", "RC-CLIN", "RC-COMM", "RC-FIN", "RC-ID", "RC-INT", "RC-METER", "RC-SEC", "RC-TMP"],
    "migration_refs_used_in_section_3": {
        "0004": "seed tenant 1's appointment counter from appointment_ref_seq; version columns",
        "0005": "per-tenant natural keys (patients phone and telegram, staff username, appointments ref, clinic_info topic)",
        "0010": "staff_users username and password_hash lose NOT NULL",
        "0011": "branches with tenant 1 main branch; branch_id backfill; doctor_branches; clinic_settings key to tenant_id; roster exclusion constraint",
        "0012": "consent ledger and Phase 1 consent backfill",
        "0013": "account holders split and backfill; relaxed patient identity check",
        "0014": "channels tables, messages partitioned by month (agent B's catalogue)",
        "0016": "Phase 1 channel tables extended (handoff_tickets.patient_id and notifications appointment_id, patient_id lose NOT NULL)",
        "0018": "double-booking guard widened (code in 3.6)",
        "0021": "clinic_info unique key gains branch and locale",
        "0027": "contract: patients.telegram_user_id and per-tenant phone uniqueness dropped",
        "0028": "contract: staff_users password columns and role dropped, login_failures and clinic.staff_sessions retired",
        "0029": "contract: clinic_settings.id and the appointment_ref_seq default dropped",
        "p001": "platform branch: tenant 1 row",
    },
    "anchors_linked_but_owned_elsewhere": ["s4-1", "s4-3", "s4-5", "s4-7", "s4-9", "s5-1", "s5-3", "s5-5", "s5-6", "s5-7", "s5-8", "s6", "s8"],
    "proposed": [
        "DATA-A-01 Staff sessions live in platform.staff_sessions (T6, definer functions only), matching section 2; Phase 1 clinic.staff_sessions serves legacy password sign-in until contract 0028 drops it (temporary same-name exception to 1.1)",
        "DATA-A-02 slot_holds table for payment, HIS and waitlist holds; waitlist holds carry their own exclusion constraint, and a trigger pair with a per-doctor transaction advisory lock makes appointments and waitlist holds mutually exclusive (READ COMMITTED enforced)",
        "DATA-A-03 Nine appointment statuses including his_rejected; the frontend's confirming and failed map to pending_his + his_sync_status and his_rejected",
        "DATA-A-04 Departments are a tenant-wide catalogue switched on per branch (branch_departments); doctors link to branches (doctor_branches) and rosters reference that link; a GiST exclusion constraint stops overlapping sessions across branches; the travel buffer is a service check",
        "DATA-A-05 record_group on patients and account_holders keeps legal-entity groups' records separate while share_patient_record_across_branches is off (E01-S07-AC5)",
        "DATA-A-06 Plans carry no prices; versioned price_books and price_book_items with a two-person publish rule; subscriptions point at the contracted version",
        "DATA-A-07 platform.facilities is the billing mirror of branches (facility-days, GSTIN mapping)",
        "DATA-A-08 messages partitioned monthly (HLD 8.8); audit_log, webhook_inbox and outbox_events not partitioned, a deviation from HLD 8.8, because their unique keys must hold across months or the Phase 1 conversion is not yet worth it",
        "DATA-A-09 Analytics roll-ups are RLS tables in the analytics schema refreshed per tenant, not materialized views (refines ADR-226)",
        "DATA-A-10 knowledge_chunks.embedding is halfvec(768) for text-embedding-005 (ADR-230), nullable for text no India-committed model may embed yet; model changes run side by side in a new column; branch_id and department_id scope columns",
        "DATA-A-11 unrouted_webhooks stores nothing about the sender (P2-S03-AC2); the earlier encrypted-payload design is withdrawn",
        "DATA-A-12 job_runs unique key adds scope_key to backend 8.5's (job_name, tenant_id, window_start) for per-account, per-connector and per-cluster jobs",
        "DATA-A-13 Phase 1 notifications becomes the outbox of the multi-channel notification service; its global (appointment_id, kind) unique key becomes a partial per-tenant key",
        "DATA-A-14 scheduled_jobs holds only the one-off timers of backend 8.5 (16 job_kind values); recurring work is recorded in job_runs",
        "DATA-A-15 Gap-free invoice numbering per series and financial year (invoice_series)",
        "DATA-A-16 Cross-cluster references (platform to tenant data, tenant data to platform) are plain uuid columns checked by the service",
        "DATA-A-17 Gap fill (12 Dec 2026): 16 tables and 1 view added for the task breakdown (patient_change_requests, outbound_cli_flags, provider_rate_cards, usage_rollups, mrr_snapshots, tenant_assignments, idp_group_mappings, channel_opt_outs, knowledge_questions, drug_master, teleconsult_events, survey_response_exclusions, complaint_tag_agreement, code_system_versions, code_system_concepts, fact_enquiries; view inbox_items)",
        "DATA-A-18 Profile V: a view over tenant tables is created WITH (security_invoker = true) and has no policy of its own (inbox_items)",
        "DATA-A-19 One provider rate card (provider_rate_cards) prices every meter, including Vertex AI tokens; the task name ai_price_versions is an alias",
        "DATA-A-20 The meter catalogue lives in 3.2: one usage event per provider message, purpose as an attribute (settled rule), never a second billable row",
        "DATA-A-21 An HIS record ID is a connector_mappings row (external_code, content_hash), not a his_ref column per table, so a tenant may run two HIS systems; onboarding imports match on external_id",
        "DATA-A-22 Waitlist: Accept keeps the waitlist hold for a confirm window (waitlist.confirm_hold_minutes, Proposed 10, range 5-30) while the chat asks for full name and date of birth; offers move accepted -> confirmed or lapsed; a lapsed hold is released with confirm_lapsed",
        "DATA-A-23 Prescription correction stays cancel and re-issue (E15-S02-AC4 after the PO pass): replaces_prescription_id, cancelled_at, cancelled_by, cancelled_reason; the verify page shows Cancelled and no patient data",
        "DATA-A-24 Staff work mobile (staff_users.work_phone, verified) is plain text like staff email; the _ct and _bidx rule stays for patient contact values",
        "DATA-A-25 Survey rating exclusions are a separate append-only table; survey_responses stays append-only (PO pass, E18-S08-AC5)",
        "DATA-A-26 Hourly usage_rollups on IST hours, with daily and monthly totals derived by summing (E05-S07-AC4)",
    ],
    "open_for_others": [
        "HLD 8.8 says audit_log, webhook_inbox and outbox_events are partitioned; section 3 partitions only messages (DATA-A-08, with reasons). For the HLD owner",
        "HLD 8.5 keeps provider event IDs for one year; section 3.17 and 5.1 delete inbox rows after 90 days, which covers P4-S04-AC3's 8 days. For the HLD owner",
        "Resolved in the consistency review (12 Dec 2026): backend 10.8 uses section 3's his_sync_status values; frontend 13.9 uses pending_his and his_rejected; backlog P4-S08-AC2 names both reminders and scheduled_jobs; the frontend follows the 20, 60 and 80-day rights reminders; backend parts use the canonical table names, and the alias anchors in 3.18 stay for old links",
    ],
}
(SRC.parent / "notes-a.json").write_text(json.dumps(notes, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"notes-a.json: {len(tables)} tables")
