"""Write lld/data/meta.json for the whole data LLD (sections 1-5), merging agent A's notes-a.json.

Run after agent A's final notes-a.json exists: python src/write_meta.py
"""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent
notes = json.loads((DATA / "notes-a.json").read_text(encoding="utf-8"))

CONTEXT_ORDER = [
    "platform", "identity", "org", "patients", "scheduling", "channels", "assistant", "knowledge", "care",
    "engagement", "payments", "estimates", "integration", "compliance", "analytics", "shared",
]
tables: dict[str, list[str]] = OrderedDict((c, []) for c in CONTEXT_ORDER)
for t in notes["tables"]:
    tables.setdefault(t["owner"], []).append(t["name"])
tables = OrderedDict((k, sorted(v)) for k, v in tables.items() if v)

files = sorted(p.name for p in DATA.glob("part-*.html"))
html = "".join((DATA / f).read_text(encoding="utf-8") for f in files)
anchors = sorted(set(re.findall(r'id="tbl-([a-z0-9_]+)"', html)))

sources_b = [
    "phase 2/source/DESIGN-BRIEF.md (sections 1, 5-8, 10, 11); phase 2/source/KNOWN-CONFLICTS.md (items 2, 5, 10)",
    "phase 2/source/backlog/part-a.json: P1-S06, P1-S08, P1-S09, P1-S10, P2-S01 to P2-S05, P2-S10, P2-S11, P3-S03, P4-S04, P5-S07, P6-S04, P6-S06, E01-S01, E02-S01 to E02-S10, E05-S02, E05-S05; NFR-AVAIL-1, NFR-AVAIL-2, NFR-PRIV-1, NFR-PRIV-2, NFR-PRIV-5, NFR-PRIV-7, NFR-PRIV-8, NFR-OBS-5",
    "phase 2/source/backlog/part-b.json and part-c.json: E04-S09, E06-S01, E11-S08, E12-S03, E15-S09",
    "phase 2/source/hld/part-07.html (5.9-5.11), part-09.html (6.8), part-11.html (8.1-8.4), part-12.html (8.5-8.9)",
    "phase 2/source/lld/backend/part-10.html, part-11.html (events, queues and jobs: erasure, retention.apply, audit.seal_and_anchor, checkpoints.prune), part-15.html (9.7), part-18.html (9.11, 9.12), notes-a.json",
    "phase 2/source/lld/frontend/part-09.html (13.8 DPDP erasure sequence), meta.json",
    "phase 2/source/research/data-ai-infra.md:11-15, :24-26, :38, :54-59, :65, :100-104, :114, :118 (Supabase regions, PITR, backups, logs in the EU, move by dump and restore, CMK)",
    "phase 2/source/research/security-compliance-integrations.md (DPDP Rules 6, 7, 8, 14; Act s.8; CERT-In directions)",
    "phase 2/source/research/cloud-aws-vertex.md Q2, Q4 (KMS multi-Region keys, S3 Object Lock modes, CloudWatch retention)",
    "apps/backend/migrations/versions/0001_baseline.py:27, :35-37, :42-46, :48-341, :345-349, :356-363, :370-374; 0002_patients_deleted_anonymised.py:22-25; 0003_login_failures.py:1-5, :37-50",
    "apps/backend/migrations/env.py:24-30; apps/backend/alembic.ini; apps/backend/pyproject.toml; apps/backend/uv.lock (cryptography 50.0.2)",
    "apps/backend/src/clinic/db/models.py:36-42, :159-171; db/session.py:37-41, :49, :56-57; config.py:105-109; api/app.py:39",
    "apps/backend/src/clinic/services/booking.py:31; services/admin.py:340, :490; services/patients.py:60-80, :169-198; services/staff_ops.py:337, :345-355; services/audit.py:15",
    "infrastructure/db/bootstrap.sql:7-36; infrastructure/db/bootstrap_rollback.sql; docs/architecture/database-design.md:3, :179, :215, :230, :244-259; docs/architecture/hld-lld.md:65, :110-116, :312, :419-428, :1494-1510, :1546; docs/operations/runbook.md:73; docs/tracking/decision-log.md (D-17, D-23, D-25)",
    "https://www.postgresql.org/docs/17/sql-altertable.html (fast default, SET NOT NULL with a valid CHECK, NOT VALID only for FK and CHECK, USING INDEX for PK and UNIQUE, lock levels, DROP COLUMN, DETACH PARTITION CONCURRENTLY), fetched 12 Dec 2026",
    "https://www.postgresql.org/docs/17/sql-createindex.html (CONCURRENTLY, invalid index on failure), fetched 12 Dec 2026",
    "https://www.postgresql.org/docs/17/explicit-locking.html (lock modes and conflicts), fetched 12 Dec 2026",
    "https://www.postgresql.org/docs/17/sql-copy.html (COPY FROM not supported with row-level security; identity columns), fetched 12 Dec 2026",
    "https://www.postgresql.org/docs/17/sql-set-constraints.html (when immediate constraints are checked), fetched 12 Dec 2026",
    "https://www.postgresql.org/docs/17/app-pgdump.html (row_security off by default; --exclude-table-data; data-only includes sequence values), fetched 12 Dec 2026",
    "https://alembic.sqlalchemy.org/en/latest/api/runtime.html (transaction_per_migration, autocommit_block), fetched 12 Dec 2026",
    "https://alembic.sqlalchemy.org/en/latest/cookbook.html (multiple environments from one .ini file, --name), fetched 12 Dec 2026",
    "https://supabase.com/docs/guides/platform/migrating-within-supabase/backup-restore (dump and restore commands; what is not migrated), fetched 12 Dec 2026",
    "https://raw.githubusercontent.com/langchain-ai/langgraph/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/base.py and .../aio.py (thread deletion statements, from_conn_string settings), fetched 12 Dec 2026",
    "https://langfuse.com/docs/administration/data-deletion (trace deletion API, asynchronous), fetched 12 Dec 2026",
    "https://docs.aws.amazon.com/AmazonS3/latest/userguide/replication-what-is-isnot-replicated.html (version deletes and lifecycle actions not replicated), fetched 12 Dec 2026",
    "https://docs.aws.amazon.com/kms/latest/developerguide/rotate-keys.html, deleting-keys.html, encrypt_context.html, fetched 12 Dec 2026",
    "https://www.rfc-editor.org/rfc/rfc8785 (JSON Canonicalization Scheme), fetched 12 Dec 2026",
    "https://www.knowyourgst.com/gstlaw/cgst-act/36-period-of-retention-of-accounts-36/ (secondary source for CGST s.36; not the official text)",
]
sources_s12 = [
    "Supabase dev project, queried 12 Dec 2026 (sections 2.1 and 2.3): PostgreSQL 17.11; vector 0.8.2 available; btree_gist 1.7, pgcrypto 1.3, supabase_vault 0.3.1 installed; clinic tables owned by clinic_migrator, RLS enabled not forced",
]

not_verified_s12 = [
    "Same extension versions (btree_gist, vector, pg_trgm) on Amazon RDS and Aurora in Mumbai (2.1)",
    "transaction_timeout as a role setting on the Supabase Postgres 17 build (2.3)",
    "Per-role log_statement = 'none' can be set by the Supabase project owner (2.3, 5.8)",
    "clinic.current_tenant_id() under a forced parallel plan, until the isolation test exists (2.4)",
    "asyncpg named prepared statements on the dedicated PgBouncer pooler (2.6)",
]
not_verified_b = [
    "COPY FROM into RLS-enabled, not forced, Phase 1 tables as their owner during the Paris to Mumbai restore; the PostgreSQL page says COPY FROM is unsupported with RLS (4.8; fallback described)",
    "pg_restore orders a data-only restore of the Phase 1 dump by foreign keys (4.8; fallback described)",
    "Supabase's postgres role may grant BYPASSRLS to a dedicated clinic_backup role; how RDS grants it (5.4)",
    "Time a self-hosted Langfuse v4 takes to delete traces after the API call (5.3)",
    "S3 lifecycle expiry skips an object version under an S3 legal hold without side effects (5.2)",
    "Maximum S3 Object Lock retention period, needed for 8-year audit anchors (5.7)",
    "Whether DPDP Rule 6(1)(e) and 8(3)'s one-year floor applies to records and content or only to logs of processing (5.1, RC-ID and RC-COMM floors)",
    "Indian legal minimum retention for medical records (5.1, RC-CLIN; counsel)",
    "CGST Act s.36 retention of 72 months from the annual-return due date, against the official text (5.1, RC-FIN)",
    "Postgres omits row values from unique and check violation details when RLS applies to the role (5.8; staging test)",
    "Hourly dumps finish within their interval at production size; region-loss RPO 1 hour and RTO 8 hours until a drill measures them (5.4)",
]

proposed_s12 = [
    "Tenant data stays in the existing clinic schema; no app schema; contexts are packages, not schemas (2.2, refines ADR-204)",
    "Alembic gets two histories, tenant and platform; tenant revisions never read platform (2.7, detailed in 4.9)",
]
proposed_b = [
    "DATA-B-01 Move Paris to Mumbai at Alembic head 0003 with Phase 1 code before any Phase 2 revision; data-only restore into an Alembic-built schema; Paris read-only 30 days, covering P1-S08-AC6's 14 (4.2, 4.8)",
    "DATA-B-02 Fixed IDs: tenant 1 = 00000000-0000-7000-8000-000000000001, its main branch = ...0002, as literals in revisions and in clinic.shared.tenancy (4.3)",
    "DATA-B-03 tenant_id added with a constant tenant-1 default (no UPDATE, no batches, audit trigger untouched); batches of 5,000 only for per-row backfills (refines P2-S05-AC3) (4.3)",
    "DATA-B-04 Release steps R0.1 (code N0 + 0004-0006), R0.2 (0007), R0.3 (0008-0009) with gates G1-G3; no second tenant until every cluster is at 0009 (4.2, 4.5)",
    "DATA-B-05 Migration rules M-1 to M-15: PHASE per revision, transaction_per_migration=True, lock budgets (3 s timeout, 1 s measured hold), CONCURRENTLY in autocommit blocks, NOT VALID then VALIDATE, NOT NULL via CHECK, downgrades that refuse to lose data unless -x allow_data_loss with an approved change, pre-contract dumps (4.1)",
    "DATA-B-06 Revision catalogue 0004-0029 with the shared-kernel tables in 0004 and the grouping of 0014-0026 (4.6)",
    "DATA-B-07 tenant_directory SELECT policy on organisations for clinic_migrator, so revisions on dedicated clusters can list tenants after FORCE RLS (4.5; touches section 3.4)",
    "DATA-B-08 Tenant 1 keeps taking appointment numbers from appointment_ref_seq until contract 0029, so Phase 1 and Phase 2 code never issue the same number (4.3)",
    "DATA-B-09 Double-booking guard over the four slot-occupying statuses (widens P2-S04-AC4, KNOWN-CONFLICTS item 5) (4.7)",
    "DATA-B-10 Two Alembic environments in one alembic.ini selected with --name; platform revisions p001-p004; deploy order platform, shared tenant, dedicated clusters (4.9)",
    "DATA-B-11 Migrated Phase 1 consent evidence: notice_versions.source and consent_records.source = 'phase1_migration' (insert guarded to clinic_migrator, audited per batch) are the only rows ck_notice_versions_published and ck_consent_records_staff let through without an approver or a staff actor; a migrated notice is consent_text version 0 and a migrated actor-less row carries evidence_ref 'phase1:actor-unknown' (4.4, 3.15)",
    "DATA-B-12 Twelve retention classes RC-* with seed values and their mapping to the HLD's RET-* classes; message bodies 365 days after the last message, recordings 90, bookings 1,095, checkpoints 30, traces 90 (5.1)",
    "DATA-B-13 Retention engine: dry run within 7 days before enabling; pooled partitions dropped only after the longest tenant period; S3 objects deleted by version in both Regions, lifecycle backstop, S3 legal holds on held objects (5.2)",
    "DATA-B-14 Erasure order: inventory of opaque IDs, external stores, database last; certificate only when every step is verified (5.3)",
    "DATA-B-15 clinic.erase_append_only definer function with a fixed allow-list, and an override in reject_append_only_change for it; audit_log, audit_chain and consent_records never edited (5.3; touches section 2.5)",
    "DATA-B-16 Erasure replay entries in S3 (HMAC subject hash, 90 days); a restored database stays read-only until the replay has run (5.4)",
    "DATA-B-17 clinic_backup role with BYPASSRLS for pg_dump; dump objects under S3 Object Lock governance mode (5.4)",
    "DATA-B-18 Field encryption: AES-256-GCM, AAD adds the row ID to tenant, table and column; ciphertext layout with key version; data-key cache 5 minutes or 10,000 uses; yearly data-key rotation with a re-encryption job (5.5)",
    "DATA-B-19 Contact values encrypted with a blind index: phone_ct, phone_bidx and phone_last4 on account_holders and patients (unique on the blind index on account_holders only), whatsapp_wa_id_ct and email_ct on account_holders, conversations.external_thread_key_ct and calls.remote_number_ct; plaintext patients.phone dropped in contract 0027 (resolves E06-S01-AC4, E03-S06-AC3 and HLD 8.4 against section 3) (3.5, 3.7, 4.4, 5.5)",
    "DATA-B-20 Blind indexes with domain separation, per-tenant index key, dual-version lookup during rotation; no KMS HMAC keys (5.6)",
    "DATA-B-21 Audit chain built by a per-minute sealer job audit.chain with a 2-minute margin; JCS canonical rows with bigint as strings; daily anchor job audit.anchor at 00:30 IST dated by UTC, S3 Object Lock compliance mode for 8 years (5.7; backend 8.5 lists both jobs)",
    "DATA-B-22 Offboarding: export 30 days, whole-tenant deletion per cluster, knowledge_chunks partition detached and dropped, KMS key deletion with a 30-day wait, tenant replay entry (5.9)",
    "DATA-B-23 Tables R0 stories need move into R0 revisions: platform_audit_log and platform_outbox_events to p001; unrouted_webhooks, plans, features, plan_features, tenant_entitlements and job_runs to the R0 platform revisions of P2-S03-T01, P2-S07-T01 and P4-S03-T02 (revision IDs in build order); prompt_versions and prompt_rollouts to p002; tenant_identifier_patterns to tenant revision 0011 (4.6, 4.9)",
    "DATA-B-24 Gap-fill additions placed per revision in the 4.6 table 'Additions for the task breakdown'; teleconsults is created by 0024 (4.6)",
    "DATA-B-25 Erasure cascade lines for the new personal data, and teleconsult_events on the clinic.erase_append_only allow-list (5.3)",
]

conflicts = [
    "Resolved (consistency review): phone numbers and other contact values were plaintext in section 3; E06-S01-AC4 and HLD 8.4 require encryption with a blind index. Section 3 now follows DATA-B-19.",
    "Resolved (consistency review): ck_notice_versions_published and ck_consent_records_staff blocked a truthful 0012 backfill of Phase 1 consents. Section 3.15 now has the explicit, guarded and audited source = 'phase1_migration' exception (DATA-B-11).",
    "Resolved (consistency review): retention job time. Backend retention.apply now runs at 02:00 IST, the backlog's time (E02-S05-AC2).",
    "Audit chain timing: backend 8.5 now has the per-minute sealer audit.chain and the daily audit.anchor at 00:30 IST, as 5.7 says. Open for the backlog owner: E02-S09-AC1 and AC2 describe hashing each row as it is written with writes serialised per tenant; 5.7 seals within about 3 minutes by one sealer per tenant instead, so writers never wait on a per-tenant lock.",
    "P2-S04-AC3 makes patients.phone unique per tenant; with family booking (E06) dependants share the account holder's number. Sections 3 and 4 keep that uniqueness only on account_holders (per tenant and record group) and drop it from patients in contract 0027. Open for the backlog owner: AC3 should name account_holders.",
    "Webhook inbox: HLD 8.5 keeps provider event IDs one year; section 3.17 deletes inbox rows after 90 days. Section 5.1 follows section 3 (P4-S04-AC3 needs 8 days).",
    "Paris overlap: P1-S08-AC6 allows deletion after 14 days; HLD 8.9 keeps a 30-day overlap. Section 4.8 keeps Paris 30 days, which satisfies both.",
    "Region-loss targets: NFR-AVAIL-2 asks RPO 5 minutes and RTO 4 hours; verified Supabase features give RPO 1 hour and RTO 8 hours until a drill (HLD 5.10). Open decision for the user.",
    "Section 2 (earlier run) listed voice-agent as a user of clinic_app, clinic_agent_state and an asyncpg pool; the backend design gives it no database access. Fixed in part-02.html (2.3, 2.6).",
    "Section 2.6 cited 'LangGraph README, via Context7' (not verifiable now); replaced by the library source read 12 Dec 2026 in part-02.html.",
    "Section 2.7 moved a tenant's rows with COPY into forced-RLS tables, which PostgreSQL does not support; part-02.html now loads through staging tables and INSERT ... SELECT.",
]

meta = {
    "h1": "SlotSense AI Phase 2 LLD: data conventions, topology, model, migration and lifecycle",
    "lead": (
        "Sections 1 to 5 of the low-level design: the rules every table follows, the Supabase and dedicated-cluster "
        "topology with forced row-level security, the 224 tables and one view by bounded context, the reversible migration from "
        "the Phase 1 Paris database to multi-tenant Mumbai, and how data is retained, erased, backed up, encrypted "
        "and audited. Engineers implement it migration by migration."
    ),
    "owner": "LLD-data (principal database engineer): sections 1-2 from the first run, section 3 by agent A, sections 4-5 and this file by agent B",
    "sections": ["s1", "s2", "s3", "s4", "s5"],
    "files": files,
    "sources": notes.get("sources", []) + sources_s12 + sources_b,
    "not_verified": not_verified_s12 + notes.get("not_verified", []) + not_verified_b,
    "tables": tables,
    "table_count": sum(len(v) for v in tables.values()),
    "table_aliases": notes.get("aliases", {}),
    "migration_revisions": {
        "tenant": ["0004", "0005", "0006", "0007", "0008", "0009", "0010", "0011", "0012", "0013", "0014", "0015",
                   "0016", "0017", "0018", "0019", "0020", "0021", "0022", "0023", "0024", "0025", "0026",
                   "0027", "0028", "0029"],
        "platform": ["p001", "p002", "p003", "p004"],
    },
    "retention_classes": ["RC-AUDIT", "RC-SEC", "RC-ID", "RC-BOOK", "RC-COMM", "RC-CLIN", "RC-FIN", "RC-METER",
                          "RC-AI", "RC-INT", "RC-TMP", "RC-CFG"],
    "proposed": proposed_s12 + notes.get("proposed", []) + proposed_b,
    "conflicts": conflicts,
    "open_for_others": notes.get("open_for_others", []),
}

missing = [t for c in tables.values() for t in c if t not in anchors]
if missing:
    raise SystemExit(f"tables without an anchor in the parts: {missing}")
(DATA / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"meta.json: {meta['table_count']} tables, {len(meta['proposed'])} proposed, "
      f"{len(meta['not_verified'])} not verified, {len(files)} files")
