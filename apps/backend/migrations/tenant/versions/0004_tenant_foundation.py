"""Tenant foundation: tenant 1 from clinic_settings, tenant_id on every Phase 1 table, a fingerprint guard
(P2-S05; data LLD 1.7, 2.4, 2.5, 3.4, 3.17, 4.1, 4.3).

Expand revision for release R0.1, run as clinic_migrator with search_path set to the tenant schema (env.py),
in one transaction (rule M-2) under lock_timeout = '3s' (rule M-3):

1. Lock the 15 Phase 1 tables in SHARE mode (writes wait; reads go on only until step 4) and fingerprint
   them: row counts and ordered hashes of the frozen Phase 1 columns (fingerprint.py). The lock makes the
   comparison in step 5 exact, so a write from the running application cannot look like lost data.
2. Create <schema>.current_tenant_id(), which raises SQLSTATE 42501 when app.tenant_id is unset or empty
   (section 2.4), then organisations, tenant_counters and the shared-kernel tables, born final (rule M-11):
   tenant_id defaulting to the helper (organisations: its key, no default), row-level security enabled and
   forced, and one tenant_isolation policy of template T1.
3. Where the Phase 1 data lives (the single clinic_settings row), insert tenant 1's organisations row (names
   from clinic_name, kind 'clinic') and its appointment counter (prefix APT) at the value appointment_ref_seq
   would issue next, under tenant 1's context. Elsewhere tenant 1 is onboarded like any other tenant. A
   clinic_name the organisations name checks would reject is counted and refused first, because a failing
   check's error carries the row in its DETAIL (rule M-14).
4. Add tenant_id with the tenant-1 constant default to the 15 Phase 1 tables, and version to the 8 mutable
   ones that section 3 lists. Each ALTER TABLE holds ACCESS EXCLUSIVE until the revision commits, so reads
   of these tables wait too: about 30 s from a developer PC to Mumbai, and about 48 s for the downgrade
   (15 December 2026). Constant defaults are stored once in the catalog: no rewrite and no UPDATE,
   so audit_log's append-only trigger never fires (rule M-7). NOT NULL follows in 0005. The Phase 1 tables
   keep app_access until 0008 drops it, and 0009 forces them and takes the default from the context (data
   LLD 4.5); until 0008, Phase 1 code, which sets no tenant, keeps working and writes tenant 1's rows.
5. Fingerprint again. Unless every count and hash is unchanged and no row reads another tenant, raise, which
   rolls the revision back. The report (counts and hashes only, rule M-14) is printed as one JSON line.

Downgrade (rule M-12): refuses, printing counts only, while rows this revision did not create exist. Another
tenant's Phase 1 rows always refuse it: without tenant_id they would merge into tenant 1's data, so no flag
overrides that; move or erase that tenant first. Rows in this revision's own tables (another tenant's
organisation or counter, any shared-kernel row) refuse it unless run with -x allow_data_loss=0004, which
drops them with the tables. Otherwise it moves appointment_ref_seq past tenant 1's counter, drops version,
tenant_id, the new tables and the helper (catalog changes), and checks the Phase 1 fingerprints are equal.

Known follow-ups, by design: the T1 policies name the roles that exist today (the schema set's app, gateway
and maintenance roles, and clinic_migrator); clinic_analytics_ro and clinic_agent_state arrive with
bootstrap_phase2.sql in P2-S04. The foreign keys of dead_letters (to staff_users and connectors) are added
by the revisions that create their targets' (tenant_id, id) keys (rule M-15). Onboarding's grants to the
maintenance role (it inserts a new tenant's organisations row) come with the onboarding task.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15
"""

import json
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from typing import Literal

from alembic import context, op
from sqlalchemy import text

from clinic.config import SchemaSet
from fingerprint import (
    PHASE1_TABLES,
    TableFingerprint,
    fingerprint_tables,
    other_tenant_rows,
    verification_report,
)

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

# Data LLD 4.3: a constant here and in code, because tenant revisions never read the platform schema.
TENANT_1_ID = str(uuid.UUID("00000000-0000-7000-8000-000000000001"))
TENANT_1_KIND = "clinic"
APPOINTMENT_COUNTER, APPOINTMENT_PREFIX = "appointment", "APT"
LOCK_TIMEOUT = "3s"

# Data LLD section 3: the mutable Phase 1 tables that gain a row version (section 1.7).
VERSIONED_TABLES = (
    "staff_users", "clinic_settings", "doctors", "doctor_schedules", "patients", "appointments",
    "handoff_tickets", "clinic_info",
)  # fmt: skip
# Created in this order; dropped in reverse (tenant_counters references organisations).
NEW_TABLES = (
    "organisations", "tenant_counters", "outbox_events", "webhook_inbox", "consumed_events",
    "idempotency_keys", "scheduled_jobs", "dead_letters",
)  # fmt: skip
KERNEL_TABLES = NEW_TABLES[2:]
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# Data LLD 2.4, word for word: the unit of work recognises a missing context by SQLSTATE 42501 and this
# exact message (P2-S02-AC3).
HELPER = """
CREATE FUNCTION {s}.current_tenant_id() RETURNS uuid
    LANGUAGE plpgsql STABLE PARALLEL SAFE SET search_path = ''
AS $$
DECLARE
    raw text := current_setting('app.tenant_id', true);   -- NULL if never set in this session
BEGIN
    -- After one SET LOCAL ends, the setting reads as '' (not NULL) for the rest of the session.
    IF raw IS NULL OR raw = '' THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'tenant context is not set';
    END IF;
    RETURN raw::uuid;
END
$$"""

# Section 3.4 and 3.17. {s} is the checked tenant schema; enumerations and lengths follow sections 1.5-1.9.
TABLE_DDL = (
    """
CREATE TABLE organisations (
    tenant_id uuid NOT NULL,
    legal_name text NOT NULL,
    display_name text NOT NULL,
    kind text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_organisations PRIMARY KEY (tenant_id),
    CONSTRAINT ck_organisations_kind CHECK (kind IN ('clinic', 'hospital', 'chain')),
    CONSTRAINT ck_organisations_legal_name CHECK (char_length(legal_name) BETWEEN 2 AND 200),
    CONSTRAINT ck_organisations_display_name CHECK (char_length(display_name) BETWEEN 2 AND 120),
    CONSTRAINT ck_organisations_version CHECK (version >= 1)
)""",
    """
CREATE TABLE tenant_counters (
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    counter text NOT NULL,
    prefix text NOT NULL,
    next_value bigint NOT NULL DEFAULT 1,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_tenant_counters PRIMARY KEY (tenant_id, counter),
    CONSTRAINT ck_tenant_counters_counter CHECK (counter IN (
        'appointment', 'complaint', 'estimate', 'rights_request', 'breach', 'insurance_case', 'enquiry',
        'referral', 'prescription', 'capa'
    )),
    CONSTRAINT ck_tenant_counters_prefix CHECK (prefix ~ '^[A-Z]{{2,4}}$'),
    CONSTRAINT ck_tenant_counters_next_value CHECK (next_value >= 1),
    CONSTRAINT fk_tenant_counters_tenant_id FOREIGN KEY (tenant_id)
        REFERENCES organisations (tenant_id) ON DELETE RESTRICT
)""",
    """
CREATE TABLE outbox_events (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    event_type text NOT NULL,
    event_version smallint NOT NULL DEFAULT 1,
    aggregate_type text NOT NULL,
    aggregate_id uuid NOT NULL,
    payload jsonb NOT NULL,
    idempotency_key text NOT NULL,
    fifo_group text,
    trace_context text,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    attempts smallint NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    last_error text,
    CONSTRAINT pk_outbox_events PRIMARY KEY (id),
    CONSTRAINT uq_outbox_events_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_outbox_events_idempotency UNIQUE (tenant_id, idempotency_key),
    CONSTRAINT ck_outbox_events_payload CHECK (octet_length(payload::text) <= 65536),
    CONSTRAINT ck_outbox_events_event_version CHECK (event_version >= 1),
    CONSTRAINT ck_outbox_events_attempts CHECK (attempts >= 0),
    CONSTRAINT ck_outbox_events_text CHECK (
        char_length(event_type) BETWEEN 1 AND 100 AND char_length(aggregate_type) BETWEEN 1 AND 100
        AND char_length(idempotency_key) BETWEEN 1 AND 255 AND char_length(fifo_group) <= 128
        AND char_length(trace_context) <= 512 AND char_length(last_error) <= 2000
    )
)""",
    "CREATE INDEX ix_outbox_events_unpublished ON outbox_events (next_attempt_at) WHERE published_at IS NULL",
    """
CREATE TABLE webhook_inbox (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    provider text NOT NULL,
    provider_event_id text NOT NULL,
    event_type text,
    received_at timestamptz NOT NULL DEFAULT now(),
    payload_ct bytea,
    enc_key_version smallint,
    payload_sha256 bytea NOT NULL,
    status text NOT NULL DEFAULT 'received',
    attempts smallint NOT NULL DEFAULT 0,
    processed_at timestamptz,
    last_error text,
    purge_after timestamptz NOT NULL,
    CONSTRAINT pk_webhook_inbox PRIMARY KEY (id),
    CONSTRAINT uq_webhook_inbox_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_webhook_inbox_provider_event UNIQUE (tenant_id, provider, provider_event_id),
    CONSTRAINT ck_webhook_inbox_provider CHECK (provider IN (
        'whatsapp', 'telegram', 'razorpay', 'cashfree', 'payu', 'abdm', 'his', 'telephony'
    )),
    CONSTRAINT ck_webhook_inbox_status CHECK (
        status IN ('received', 'processing', 'processed', 'failed', 'ignored')
    ),
    CONSTRAINT ck_webhook_inbox_payload_sha256 CHECK (octet_length(payload_sha256) = 32),
    CONSTRAINT ck_webhook_inbox_enc_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_webhook_inbox_attempts CHECK (attempts >= 0),
    CONSTRAINT ck_webhook_inbox_text CHECK (
        char_length(provider_event_id) BETWEEN 1 AND 255 AND char_length(event_type) <= 100
        AND char_length(last_error) <= 200
    )
)""",
    "CREATE INDEX ix_webhook_inbox_pending ON webhook_inbox (received_at) "
    "WHERE status IN ('received', 'failed')",
    "CREATE INDEX ix_webhook_inbox_purge ON webhook_inbox (purge_after) WHERE payload_ct IS NOT NULL",
    """
CREATE TABLE consumed_events (
    consumer text NOT NULL,
    event_id uuid NOT NULL,
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    consumed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_consumed_events PRIMARY KEY (consumer, event_id),
    CONSTRAINT ck_consumed_events_consumer CHECK (char_length(consumer) BETWEEN 1 AND 100)
)""",
    "CREATE INDEX ix_consumed_events_consumed_at ON consumed_events (consumed_at)",
    """
CREATE TABLE idempotency_keys (
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    scope text NOT NULL,
    key text NOT NULL,
    actor text NOT NULL,
    request_hash bytea NOT NULL,
    status text NOT NULL DEFAULT 'in_progress',
    response_status smallint,
    response_ct bytea,
    enc_key_version smallint,
    resource_type text,
    resource_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    CONSTRAINT pk_idempotency_keys PRIMARY KEY (tenant_id, scope, key),
    CONSTRAINT ck_idempotency_keys_status CHECK (status IN ('in_progress', 'completed')),
    CONSTRAINT ck_idempotency_keys_request_hash CHECK (octet_length(request_hash) = 32),
    CONSTRAINT ck_idempotency_keys_response_status CHECK (response_status BETWEEN 100 AND 599),
    CONSTRAINT ck_idempotency_keys_enc_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_idempotency_keys_text CHECK (
        char_length(scope) BETWEEN 1 AND 200 AND char_length(key) BETWEEN 1 AND 255
        AND char_length(actor) BETWEEN 1 AND 100 AND char_length(resource_type) <= 100
    )
)""",
    "CREATE INDEX ix_idempotency_keys_expires_at ON idempotency_keys (expires_at)",
    """
CREATE TABLE scheduled_jobs (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    job_kind text NOT NULL,
    branch_id uuid,
    subject_type text NOT NULL,
    subject_id uuid NOT NULL,
    due_at timestamptz NOT NULL,
    idempotency_key text NOT NULL,
    status text NOT NULL DEFAULT 'scheduled',
    claimed_at timestamptz,
    attempts smallint NOT NULL DEFAULT 0,
    last_error text,
    CONSTRAINT pk_scheduled_jobs PRIMARY KEY (id),
    CONSTRAINT uq_scheduled_jobs_idempotency UNIQUE (tenant_id, idempotency_key),
    CONSTRAINT ck_scheduled_jobs_job_kind CHECK (job_kind IN (
        'handoff_sla', 'callback_sla', 'interrupt_expiry', 'complaint_ack_deadline',
        'complaint_resolve_deadline', 'journey_flag_response', 'journey_checkin_unanswered',
        'rights_request_deadline', 'breach_certin_clock', 'breach_board_clock', 'irdai_preauth_1h',
        'irdai_discharge_3h', 'delivery_fallback', 'teleconsult_doctor_not_joined',
        'teleconsult_video_meter_fallback', 'waitlist_offer_expiry', 'knowledge_question_response'
    )),
    CONSTRAINT ck_scheduled_jobs_status CHECK (
        status IN ('scheduled', 'claimed', 'done', 'cancelled', 'failed')
    ),
    CONSTRAINT ck_scheduled_jobs_attempts CHECK (attempts >= 0),
    CONSTRAINT ck_scheduled_jobs_text CHECK (
        char_length(subject_type) BETWEEN 1 AND 100 AND char_length(idempotency_key) BETWEEN 1 AND 255
        AND char_length(last_error) <= 2000
    )
)""",
    "CREATE INDEX ix_scheduled_jobs_due ON scheduled_jobs (due_at) WHERE status = 'scheduled'",
    # Profile M (section 1.10). The foreign keys of connector_id and replayed_by need their targets'
    # (tenant_id, id) keys and come with the revisions that build them (rule M-15).
    """
CREATE TABLE dead_letters (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT {s}.current_tenant_id(),
    source text NOT NULL,
    queue_name text,
    connector_id uuid,
    message_id text NOT NULL,
    payload_ct bytea NOT NULL,
    enc_key_version smallint NOT NULL,
    error_code text NOT NULL,
    error_class text NOT NULL DEFAULT 'transient',
    error_detail text,
    correlation_id text,
    payload_object_key text,
    held_until timestamptz,
    held_by uuid,
    first_failed_at timestamptz NOT NULL,
    attempts smallint NOT NULL,
    status text NOT NULL DEFAULT 'open',
    replayed_at timestamptz,
    replayed_by uuid,
    discard_reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_dead_letters PRIMARY KEY (id),
    CONSTRAINT uq_dead_letters_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_dead_letters_message UNIQUE (tenant_id, source, message_id),
    CONSTRAINT ck_dead_letters_source CHECK (
        source IN ('sqs', 'connector', 'webhook_inbox', 'outbound_webhook')
    ),
    CONSTRAINT ck_dead_letters_error_class CHECK (error_class IN (
        'transient', 'permanent', 'schema', 'auth', 'mapping', 'patient_unmatched', 'malformed'
    )),
    CONSTRAINT ck_dead_letters_hold CHECK ((held_until IS NULL) = (held_by IS NULL)),
    CONSTRAINT ck_dead_letters_status CHECK (status IN ('open', 'replayed', 'discarded')),
    CONSTRAINT ck_dead_letters_attempts CHECK (attempts >= 0),
    CONSTRAINT ck_dead_letters_enc_key_version CHECK (enc_key_version >= 1),
    CONSTRAINT ck_dead_letters_version CHECK (version >= 1),
    CONSTRAINT ck_dead_letters_text CHECK (
        char_length(queue_name) <= 80 AND char_length(message_id) BETWEEN 1 AND 255
        AND char_length(error_code) BETWEEN 1 AND 100 AND char_length(error_detail) <= 2000
        AND char_length(correlation_id) <= 100 AND char_length(payload_object_key) <= 1024
        AND char_length(discard_reason) <= 500
    )
)""",
    "CREATE INDEX ix_dead_letters_purge ON dead_letters (tenant_id, first_failed_at) "
    "WHERE held_until IS NULL",
    "CREATE INDEX ix_dead_letters_open ON dead_letters (tenant_id, source, first_failed_at) "
    "WHERE status = 'open'",
)


def _target() -> tuple[str, SchemaSet]:
    config = op.get_context().config
    if config is None:
        raise RuntimeError("run migrations through the Alembic command line (env.py sets the target)")
    schema: str = config.attributes["schema"]
    schema_set: SchemaSet = config.attributes["schema_set"]
    names = (schema, schema_set.app_role, schema_set.gateway_role, schema_set.maintenance_role)
    for name in (*names, *PHASE1_TABLES, *NEW_TABLES):
        if not _IDENTIFIER.match(name):
            raise ValueError(f"unsafe identifier {name!r}")
    return schema, schema_set


def _lock_phase1_tables() -> None:
    # One statement, in the frozen order, so concurrent deploys queue instead of deadlocking each other.
    op.execute(f"LOCK TABLE {', '.join(PHASE1_TABLES)} IN SHARE MODE")


def _insert_tenant_1() -> None:
    """Tenant 1 where the Phase 1 data lives: the tenant schema holds the single clinic_settings row."""
    bind = op.get_bind()
    if bind.execute(text("SELECT count(*) FROM clinic_settings")).scalar_one() != 1:
        return
    # Counted first: a failing CHECK would print the row in its DETAIL (rule M-14).
    unnamed = bind.execute(
        text(
            "SELECT count(*) FROM clinic_settings WHERE NOT ("
            "char_length(left(clinic_name, 200)) BETWEEN 2 AND 200 "
            "AND char_length(left(clinic_name, 120)) BETWEEN 2 AND 120)"
        )
    ).scalar_one()
    if unnamed:
        raise RuntimeError(
            f"{revision} upgrade refused: {unnamed} clinic_settings row has a clinic_name that cannot name "
            "tenant 1's organisation (2 to 200 characters as legal_name, 2 to 120 as display_name). Correct "
            "the clinic name, then upgrade again; the revision is rolled back."
        )
    # Both tables are forced, so the owner writes under tenant 1's context like any other role.
    bind.execute(text("SELECT set_config('app.tenant_id', :tenant_id, true)"), {"tenant_id": TENANT_1_ID})
    # Values come from the rows themselves, so no name appears in the SQL text (rule M-14).
    bind.execute(
        text(
            "INSERT INTO organisations (tenant_id, legal_name, display_name, kind) "
            "SELECT CAST(:tenant_id AS uuid), left(clinic_name, 200), left(clinic_name, 120), :kind "
            "FROM clinic_settings"
        ),
        {"tenant_id": TENANT_1_ID, "kind": TENANT_1_KIND},
    )
    # The value the sequence would issue next, read without consuming it.
    bind.execute(
        text(
            "INSERT INTO tenant_counters (tenant_id, counter, prefix, next_value) "
            "SELECT CAST(:tenant_id AS uuid), :counter, :prefix, "
            "CASE WHEN is_called THEN last_value + 1 ELSE last_value END FROM appointment_ref_seq"
        ),
        {"tenant_id": TENANT_1_ID, "counter": APPOINTMENT_COUNTER, "prefix": APPOINTMENT_PREFIX},
    )
    bind.execute(text("SELECT set_config('app.tenant_id', '', true)"))


def _verify(
    step: Literal["upgrade", "downgrade"],
    schema: str,
    before: Mapping[str, TableFingerprint],
    tenant_tables: tuple[str, ...],
) -> None:
    """Fingerprint again, print the report as one JSON line and roll back unless nothing changed (LLD 4.3)."""
    bind = op.get_bind()
    started = time.monotonic()
    after = fingerprint_tables(bind, schema)
    others = other_tenant_rows(bind, schema, TENANT_1_ID, tenant_tables)
    elapsed_ms = round((time.monotonic() - started) * 1000)
    report = verification_report(revision, step, schema, before, after, others, elapsed_ms)
    print(json.dumps(report), flush=True)
    if not report["ok"]:
        raise RuntimeError(
            f"{revision} {step} refused: Phase 1 counts or hashes changed in {report['changed_tables']}, "
            f"or rows read another tenant in {report['other_tenant_tables']}; the revision is rolled back."
        )


def upgrade() -> None:
    schema, roles = _target()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    _lock_phase1_tables()
    before = fingerprint_tables(op.get_bind(), schema)

    op.execute(HELPER.format(s=schema))
    op.execute(f"REVOKE ALL ON FUNCTION {schema}.current_tenant_id() FROM PUBLIC")
    # LLD 2.4's list, less clinic_agent_state and clinic_analytics_ro (created later by P2-S04).
    op.execute(
        f"GRANT EXECUTE ON FUNCTION {schema}.current_tenant_id() "
        f"TO {roles.app_role}, {roles.gateway_role}, {roles.maintenance_role}, clinic_migrator"
    )
    for statement in TABLE_DDL:
        op.execute(statement.format(s=schema))
    policy_roles = f"{roles.app_role}, {roles.gateway_role}, {roles.maintenance_role}, clinic_migrator"
    for table in NEW_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} AS PERMISSIVE FOR ALL TO {policy_roles} "
            f"USING (tenant_id = (SELECT {schema}.current_tenant_id())) "
            f"WITH CHECK (tenant_id = (SELECT {schema}.current_tenant_id()))"
        )
    # The app role has DML on every new table through 0001's default privileges; the gateway only records
    # verified webhooks (section 3.17).
    op.execute(f"GRANT INSERT ON webhook_inbox TO {roles.gateway_role}")
    _insert_tenant_1()

    for table in PHASE1_TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN tenant_id uuid DEFAULT '{TENANT_1_ID}'::uuid")
    for table in VERSIONED_TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN version integer NOT NULL DEFAULT 1")
    _verify("upgrade", schema, before, tuple(PHASE1_TABLES))


def _refuse_data_loss(schema: str) -> None:
    """Rule M-12: drop only what this revision created; anything else is a tenant's data or evidence.

    Another tenant's Phase 1 rows (a NULL tenant_id counts) always refuse: without tenant_id they would merge
    into tenant 1's data. -x allow_data_loss=0004 covers rows in this revision's own tables only."""
    bind = op.get_bind()
    merged = {
        f"{table} (other tenants)": count
        for table, count in other_tenant_rows(bind, schema, TENANT_1_ID, tuple(PHASE1_TABLES)).items()
        if count
    }
    tenant_1 = {"t1": TENANT_1_ID}
    found = {
        "organisations": bind.execute(
            text("SELECT count(*) FROM organisations WHERE tenant_id <> CAST(:t1 AS uuid)"), tenant_1
        ).scalar_one(),
        "tenant_counters": bind.execute(
            text(
                "SELECT count(*) FROM tenant_counters "
                "WHERE NOT (tenant_id = CAST(:t1 AS uuid) AND counter = :counter)"
            ),
            {**tenant_1, "counter": APPOINTMENT_COUNTER},
        ).scalar_one(),
    }
    for table in KERNEL_TABLES:
        found[table] = bind.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608  # checked
    found = {name: count for name, count in found.items() if count}
    if merged:
        also = f" and in this revision's own tables {found}" if found else ""
        raise RuntimeError(
            f"0004 downgrade refused: other tenants' rows are in the Phase 1 tables {merged}{also}. Without "
            "tenant_id they would merge into tenant 1's data, so no flag overrides this (data LLD 4.1 rule "
            "M-12): move or erase those tenants first."
        )
    if found and context.get_x_argument(as_dictionary=True).get("allow_data_loss") != revision:
        raise RuntimeError(
            f"0004 downgrade refused: rows this revision did not create exist {found}. They are tenants' "
            "data (data LLD 4.1 rule M-12); with an approved change record run again with "
            "-x allow_data_loss=0004."
        )


def _continue_appointment_numbers() -> None:
    """Data LLD 4.3: Phase 1 numbering continues after the higher of the sequence and tenant 1's counter.
    setval is not rolled back with the transaction; it only moves the sequence forward, so a later failure
    leaves a gap in the numbers, never a duplicate."""
    bind = op.get_bind()
    counter = bind.execute(
        text(
            "SELECT next_value FROM tenant_counters "
            "WHERE tenant_id = CAST(:t1 AS uuid) AND counter = :counter"
        ),
        {"t1": TENANT_1_ID, "counter": APPOINTMENT_COUNTER},
    ).scalar_one_or_none()
    sequence_next = bind.execute(
        text("SELECT CASE WHEN is_called THEN last_value + 1 ELSE last_value END FROM appointment_ref_seq")
    ).scalar_one()
    if counter is not None and counter > sequence_next:
        bind.execute(
            text("SELECT setval('appointment_ref_seq', :next_value, false)"), {"next_value": counter}
        )


def downgrade() -> None:
    schema, _ = _target()
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    # FORCE binds the owner too: lift it so the counts below see every tenant's rows (the tables go anyway).
    for table in NEW_TABLES:
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
    _lock_phase1_tables()
    _refuse_data_loss(schema)
    before = fingerprint_tables(op.get_bind(), schema)

    _continue_appointment_numbers()
    for table in VERSIONED_TABLES:
        op.execute(f"ALTER TABLE {table} DROP COLUMN version")
    for table in PHASE1_TABLES:
        op.execute(f"ALTER TABLE {table} DROP COLUMN tenant_id")
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute(f"DROP FUNCTION {schema}.current_tenant_id()")
    _verify("downgrade", schema, before, ())
