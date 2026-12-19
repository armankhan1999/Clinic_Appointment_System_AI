"""Scheduling: slot holds, the OPD queue, doctor delays, the waitlist, no-show scores and waiting-room
displays, and the Phase 2 columns of appointments (data LLD 3.6, 4.1 rules M-3 to M-6, M-9, M-11 to M-13,
M-15; epics E14 and E19).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. appointments holds rows, so its part runs step by step under the mark of clinic.db.unfinished: the new
   columns, nullable or with a constant default; their checks, the wider list of sources and their foreign
   keys, NOT VALID and then validated; three indexes built concurrently. An appointment that the release
   before this one wrote without a branch gets its tenant's only branch, in batches, and branch_id becomes NOT
   NULL by the CHECK route. The revision refuses before it changes anything where such a tenant has no branch
   or several, because it would have to guess.
2. In the transaction that writes the version row: nine tables, born final; the pair of triggers that keeps a
   waitlist hold and an appointment off the same slot; and the foreign key of scan_share_tokens.queue_token_id
   (0013), whose parent did not exist before.

The statuses that occupy a slot are written out in both trigger functions. Until 0018 widens the status check
only `booked` of the four can occur.

his_slots.connector_id gets its foreign key in 0026, which creates connectors (rule M-15).

Downgrade: refuses, with counts only, while the new tables or columns hold data (rule M-12; overridden with
-x allow_data_loss=0017), and always while an appointment came from a source that Phase 1 does not know. The
branches it filled in stay.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import Connection, text

from batching import Backfill, run_backfill
from clinic.db.unfinished import step_by_step
from newtables import (
    LOCK_TIMEOUT,
    Target,
    as_tenant,
    count_rows,
    create_tables,
    drop_tables,
    has_column,
    refuse_data_loss,
    target,
    tenant_ids,
)
from steps import Steps, tenant_key

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

APPOINTMENT_COLUMNS = (
    "ADD COLUMN IF NOT EXISTS department_id uuid",
    "ADD COLUMN IF NOT EXISTS booked_by_account_holder_id uuid",
    "ADD COLUMN IF NOT EXISTS visit_type text NOT NULL DEFAULT 'new'",
    "ADD COLUMN IF NOT EXISTS consult_mode text NOT NULL DEFAULT 'in_person'",
    "ADD COLUMN IF NOT EXISTS hold_expires_at timestamptz",
    "ADD COLUMN IF NOT EXISTS fee_paise bigint",
    "ADD COLUMN IF NOT EXISTS fee_schedule_id uuid",
    "ADD COLUMN IF NOT EXISTS is_overbook boolean NOT NULL DEFAULT false",
    "ADD COLUMN IF NOT EXISTS overbook_approved_by uuid",
    "ADD COLUMN IF NOT EXISTS overbook_reason text",
    "ADD COLUMN IF NOT EXISTS his_appointment_id text",
    "ADD COLUMN IF NOT EXISTS his_sync_status text NOT NULL DEFAULT 'not_applicable'",
    "ADD COLUMN IF NOT EXISTS his_error_code text",
    "ADD COLUMN IF NOT EXISTS booking_channel text",
    "ADD COLUMN IF NOT EXISTS updated_by uuid",
)
NEW_COLUMNS = tuple(clause.split()[5] for clause in APPOINTMENT_COLUMNS)
NOT_DEFAULT = {
    "visit_type": "visit_type <> 'new'",
    "consult_mode": "consult_mode <> 'in_person'",
    "is_overbook": "is_overbook",
    "his_sync_status": "his_sync_status <> 'not_applicable'",
}
COLUMNS_IN_USE = " OR ".join(NOT_DEFAULT.get(column, f"{column} IS NOT NULL") for column in NEW_COLUMNS)

APPOINTMENT_CHECKS = {
    "ck_appointments_visit_type": (
        "appointments",
        "CHECK (visit_type IN ('new', 'follow_up', 'teleconsult', 'procedure'))",
    ),
    "ck_appointments_consult_mode": ("appointments", "CHECK (consult_mode IN ('in_person', 'video'))"),
    "ck_appointments_his_sync_status": (
        "appointments",
        "CHECK (his_sync_status IN ('not_applicable', 'hold_requested', 'held', 'confirm_requested', "
        "'confirmed', 'release_pending', 'released', 'failed'))",
    ),
    "ck_appointments_booking_channel": (
        "appointments",
        "CHECK (booking_channel IN ('whatsapp', 'telegram', 'web', 'voice', 'contact_centre', 'desk', "
        "'his'))",
    ),
    "ck_appointments_overbook": (
        "appointments",
        "CHECK (NOT is_overbook OR (overbook_approved_by IS NOT NULL AND overbook_reason IS NOT NULL))",
    ),
    "ck_appointments_fee": ("appointments", "CHECK (fee_paise >= 0)"),
    "ck_appointments_text": (
        "appointments",
        "CHECK (char_length(overbook_reason) BETWEEN 1 AND 500 "
        "AND char_length(his_appointment_id) BETWEEN 1 AND 255 "
        "AND char_length(his_error_code) BETWEEN 1 AND 60)",
    ),
}
PHASE1_SOURCES = "'bot', 'staff'"
WIDER_SOURCE = {
    "ck_appointments_source": (
        "appointments",
        "CHECK (source IN ('bot', 'staff', 'whatsapp', 'web', 'voice', 'contact_centre', 'his', 'walk_in'))",
    )
}
PHASE1_SOURCE = {"ck_appointments_source": ("appointments", "CHECK (source IN ('bot', 'staff'))")}

APPOINTMENT_KEYS = (
    tenant_key("appointments", "department_id", "departments"),
    tenant_key("appointments", "booked_by_account_holder_id", "account_holders"),
    tenant_key("appointments", "fee_schedule_id", "fee_schedules"),
    tenant_key("appointments", "overbook_approved_by", "staff_users"),
)
APPOINTMENT_INDEXES = {
    "ix_appointments_tenant_outcome": (
        "(tenant_id, status, start_time) WHERE status IN ('completed', 'no_show')"
    ),
    "ix_appointments_branch_start": "(tenant_id, branch_id, start_time)",
    "ix_appointments_hold_expiry": "(hold_expires_at) WHERE status = 'pending_payment'",
}
SCAN_SHARE_TOKEN = tenant_key("scan_share_tokens", "queue_token_id", "queue_tokens")

BRANCHES = Backfill(
    name="appointments_branch",
    table="appointments",
    key="id",
    statement=(
        "UPDATE appointments SET branch_id = (SELECT id FROM branches WHERE tenant_id = current_tenant_id()) "
        "WHERE id = ANY(:keys) AND branch_id IS NULL"
    ),
    remaining="SELECT count(*) FROM appointments WHERE branch_id IS NULL",
)
WITHOUT_BRANCH = text(
    "SELECT (SELECT count(*) FROM appointments WHERE branch_id IS NULL) AS appointments, "
    "(SELECT count(*) FROM branches) AS branches"
)

TABLES = (
    "slot_holds", "his_slots", "queue_tokens", "queue_events", "doctor_delays", "waitlist_entries",
    "waitlist_offers", "no_show_scores", "display_devices",
)  # fmt: skip
APPEND_ONLY = ("queue_events", "no_show_scores")
TABLE_DDL = (
    """
CREATE TABLE slot_holds (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid NOT NULL,
    doctor_id uuid NOT NULL,
    start_time timestamptz NOT NULL,
    end_time timestamptz NOT NULL,
    kind text NOT NULL,
    status text NOT NULL DEFAULT 'active',
    appointment_id uuid,
    expires_at timestamptz NOT NULL,
    his_hold_ref text,
    his_hold_expires_at timestamptz,
    idempotency_key text NOT NULL,
    release_reason text,
    released_by uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_slot_holds PRIMARY KEY (id),
    CONSTRAINT uq_slot_holds_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ex_slot_holds_no_overlap EXCLUDE USING gist (tenant_id WITH =, doctor_id WITH =,
        tstzrange(start_time, end_time) WITH &&) WHERE (status = 'active' AND kind = 'waitlist'),
    CONSTRAINT ck_slot_holds_times CHECK (end_time > start_time),
    CONSTRAINT ck_slot_holds_bound CHECK (kind IN ('waitlist', 'overbook') OR appointment_id IS NOT NULL),
    CONSTRAINT ck_slot_holds_kind CHECK (kind IN ('payment', 'his', 'waitlist', 'overbook')),
    CONSTRAINT ck_slot_holds_staff_release CHECK (release_reason IS DISTINCT FROM 'staff_withdrew' OR
        released_by IS NOT NULL),
    CONSTRAINT ck_slot_holds_status CHECK (status IN ('active', 'converted', 'released', 'expired')),
    CONSTRAINT ck_slot_holds_release_reason CHECK (release_reason IN ('expired', 'confirm_lapsed',
        'patient_declined', 'staff_withdrew', 'his_rejected', 'payment_failed', 'converted')),
    CONSTRAINT ck_slot_holds_version CHECK (version >= 1),
    CONSTRAINT ck_slot_holds_text CHECK (char_length(his_hold_ref) BETWEEN 1 AND 255 AND
        char_length(idempotency_key) BETWEEN 1 AND 255),
    CONSTRAINT fk_slot_holds_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES appointments
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_slot_holds_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_slot_holds_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_slot_holds_released_by FOREIGN KEY (tenant_id, released_by) REFERENCES staff_users
        (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_slot_holds_appointment ON slot_holds (tenant_id, appointment_id) WHERE status "
    "= 'active' AND appointment_id IS NOT NULL",
    "CREATE UNIQUE INDEX ux_slot_holds_idempotency ON slot_holds (tenant_id, idempotency_key)",
    "CREATE INDEX ix_slot_holds_expiry ON slot_holds (expires_at) WHERE status = 'active'",
    """
CREATE TABLE his_slots (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    connector_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    doctor_id uuid NOT NULL,
    start_time timestamptz NOT NULL,
    end_time timestamptz NOT NULL,
    his_slot_ref text,
    status text NOT NULL DEFAULT 'free',
    synced_at timestamptz NOT NULL DEFAULT now(),
    his_content_hash bytea,
    CONSTRAINT pk_his_slots PRIMARY KEY (id),
    CONSTRAINT ck_his_slots_status CHECK (status IN ('free', 'held', 'booked', 'blocked')),
    CONSTRAINT ck_his_slots_his_content_hash CHECK (octet_length(his_content_hash) = 32),
    CONSTRAINT ck_his_slots_times CHECK (end_time > start_time),
    CONSTRAINT ck_his_slots_text CHECK (char_length(his_slot_ref) BETWEEN 1 AND 255),
    CONSTRAINT fk_his_slots_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_his_slots_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id, id)
        ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_his_slots_slot ON his_slots (tenant_id, doctor_id, start_time)",
    "CREATE INDEX ix_his_slots_search ON his_slots (tenant_id, branch_id, start_time) WHERE status = 'free'",
    """
CREATE TABLE queue_tokens (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid NOT NULL,
    department_id uuid,
    doctor_id uuid,
    appointment_id uuid,
    patient_id uuid NOT NULL,
    service_date date NOT NULL,
    token_label text NOT NULL,
    sequence_no integer NOT NULL,
    kind text NOT NULL,
    priority_reason text,
    status text NOT NULL DEFAULT 'waiting',
    arrived_opd_at timestamptz NOT NULL,
    called_at timestamptz,
    pre_assessment_at timestamptz,
    consultant_started_at timestamptz,
    consultant_started_source text,
    completed_at timestamptz,
    transferred_from_id uuid,
    room text,
    started_by_role text,
    eta_low_min smallint,
    eta_high_min smallint,
    eta_method text,
    eta_computed_at timestamptz,
    updates_sent smallint NOT NULL DEFAULT 0,
    last_update_position smallint,
    last_update_eta_low_min smallint,
    last_update_eta_high_min smallint,
    updates_opted_out_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_queue_tokens PRIMARY KEY (id),
    CONSTRAINT uq_queue_tokens_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_queue_tokens_priority CHECK ((kind = 'priority') = (priority_reason IS NOT NULL)),
    CONSTRAINT ck_queue_tokens_started_by CHECK (started_by_role IS NULL OR started_by_role IN
        ('consultant', 'resident', 'junior_doctor')),
    CONSTRAINT ck_queue_tokens_eta CHECK ((eta_low_min IS NULL) = (eta_high_min IS NULL) AND (eta_low_min IS
        NULL OR (eta_low_min >= 0 AND eta_high_min >= eta_low_min))),
    CONSTRAINT ck_queue_tokens_updates CHECK (updates_sent >= 0),
    CONSTRAINT ck_queue_tokens_kind CHECK (kind IN ('appointment', 'walk_in', 'priority')),
    CONSTRAINT ck_queue_tokens_priority_reason CHECK (priority_reason IN ('elderly', 'disability',
        'pregnancy', 'emergency_referral')),
    CONSTRAINT ck_queue_tokens_status CHECK (status IN ('waiting', 'called', 'in_consultation', 'completed',
        'skipped', 'no_show', 'transferred', 'cancelled')),
    CONSTRAINT ck_queue_tokens_consultant_started_source CHECK (consultant_started_source IN ('doctor_tap',
        'his', 'correction')),
    CONSTRAINT ck_queue_tokens_numbers CHECK (sequence_no >= 1 AND last_update_position >= 1 AND
        last_update_eta_low_min >= 0 AND last_update_eta_high_min >= last_update_eta_low_min),
    CONSTRAINT ck_queue_tokens_version CHECK (version >= 1),
    CONSTRAINT ck_queue_tokens_text CHECK (char_length(token_label) BETWEEN 1 AND 20 AND char_length(room)
        BETWEEN 1 AND 40 AND char_length(eta_method) BETWEEN 1 AND 100),
    CONSTRAINT fk_queue_tokens_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES
        appointments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_queue_tokens_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_queue_tokens_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_queue_tokens_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_queue_tokens_transferred_from_id FOREIGN KEY (tenant_id, transferred_from_id) REFERENCES
        queue_tokens (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_queue_tokens_label ON queue_tokens (tenant_id, branch_id, service_date, "
    "token_label)",
    "CREATE UNIQUE INDEX ux_queue_tokens_appointment ON queue_tokens (tenant_id, appointment_id) WHERE "
    "appointment_id IS NOT NULL",
    "CREATE INDEX ix_queue_tokens_doctor_history ON queue_tokens (tenant_id, doctor_id, service_date) "
    "WHERE completed_at IS NOT NULL",
    "CREATE INDEX ix_queue_tokens_live ON queue_tokens (tenant_id, branch_id, service_date, doctor_id, "
    "status)",
    """
CREATE TABLE queue_events (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    queue_token_id uuid NOT NULL,
    event text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    actor text NOT NULL,
    old_value timestamptz,
    new_value timestamptz,
    reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_queue_events PRIMARY KEY (id),
    CONSTRAINT uq_queue_events_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_queue_events_correction CHECK (event <> 'corrected' OR reason IS NOT NULL),
    CONSTRAINT ck_queue_events_event CHECK (event IN ('arrived', 'called', 'recalled', 'skipped',
        'pre_assessment', 'started', 'completed', 'transferred', 'corrected')),
    CONSTRAINT ck_queue_events_text CHECK (char_length(actor) BETWEEN 1 AND 100 AND char_length(reason)
        BETWEEN 1 AND 500),
    CONSTRAINT fk_queue_events_queue_token_id FOREIGN KEY (tenant_id, queue_token_id) REFERENCES
        queue_tokens (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_queue_events_token ON queue_events (tenant_id, queue_token_id, occurred_at)",
    """
CREATE TABLE doctor_delays (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    doctor_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    service_date date NOT NULL,
    delay_minutes smallint NOT NULL,
    reason_code text NOT NULL,
    announced_by uuid NOT NULL,
    announced_at timestamptz NOT NULL DEFAULT now(),
    cleared_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_doctor_delays PRIMARY KEY (id),
    CONSTRAINT uq_doctor_delays_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_doctor_delays_reason_code CHECK (reason_code IN ('running_late', 'emergency', 'surgery',
        'break', 'other')),
    CONSTRAINT ck_doctor_delays_delay_minutes CHECK (delay_minutes BETWEEN 5 AND 480),
    CONSTRAINT ck_doctor_delays_version CHECK (version >= 1),
    CONSTRAINT fk_doctor_delays_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors (tenant_id,
        id) ON DELETE RESTRICT,
    CONSTRAINT fk_doctor_delays_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches (tenant_id,
        id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_doctor_delays_active ON doctor_delays (tenant_id, branch_id, service_date) WHERE "
    "cleared_at IS NULL",
    """
CREATE TABLE waitlist_entries (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    patient_id uuid NOT NULL,
    account_holder_id uuid NOT NULL,
    branch_id uuid NOT NULL,
    doctor_id uuid,
    department_id uuid,
    earliest_date date NOT NULL,
    latest_date date NOT NULL,
    day_parts text[] NOT NULL DEFAULT '{morning,afternoon,evening}',
    source_appointment_id uuid,
    status text NOT NULL DEFAULT 'active',
    priority smallint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_waitlist_entries PRIMARY KEY (id),
    CONSTRAINT uq_waitlist_entries_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_waitlist_entries_target CHECK (doctor_id IS NOT NULL OR department_id IS NOT NULL),
    CONSTRAINT ck_waitlist_entries_dates CHECK (latest_date >= earliest_date),
    CONSTRAINT ck_waitlist_entries_day_parts CHECK (day_parts <@ ARRAY['morning', 'afternoon', 'evening']
        AND cardinality(day_parts) BETWEEN 1 AND 3),
    CONSTRAINT ck_waitlist_entries_status CHECK (status IN ('active', 'offered', 'booked', 'expired',
        'cancelled')),
    CONSTRAINT ck_waitlist_entries_version CHECK (version >= 1),
    CONSTRAINT fk_waitlist_entries_patient_id FOREIGN KEY (tenant_id, patient_id) REFERENCES patients
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_waitlist_entries_account_holder_id FOREIGN KEY (tenant_id, account_holder_id) REFERENCES
        account_holders (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_waitlist_entries_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_waitlist_entries_doctor_id FOREIGN KEY (tenant_id, doctor_id) REFERENCES doctors
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_waitlist_entries_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES
        departments (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_waitlist_entries_source_appointment_id FOREIGN KEY (tenant_id, source_appointment_id)
        REFERENCES appointments (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_waitlist_entries_match ON waitlist_entries (tenant_id, branch_id, doctor_id, "
    "earliest_date) WHERE status = 'active'",
    """
CREATE TABLE waitlist_offers (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    waitlist_entry_id uuid NOT NULL,
    slot_hold_id uuid NOT NULL,
    batch_no smallint NOT NULL,
    sent_at timestamptz,
    expires_at timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    accepted_at timestamptz,
    confirmed_at timestamptz,
    appointment_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_waitlist_offers PRIMARY KEY (id),
    CONSTRAINT uq_waitlist_offers_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_waitlist_offers_confirmed CHECK ((status = 'confirmed') = (confirmed_at IS NOT NULL AND
        appointment_id IS NOT NULL) AND (status NOT IN ('accepted', 'confirmed', 'lapsed') OR accepted_at IS
        NOT NULL)),
    CONSTRAINT ck_waitlist_offers_status CHECK (status IN ('pending', 'sent', 'accepted', 'confirmed',
        'lapsed', 'declined', 'expired', 'taken')),
    CONSTRAINT ck_waitlist_offers_batch_no CHECK (batch_no >= 1),
    CONSTRAINT ck_waitlist_offers_version CHECK (version >= 1),
    CONSTRAINT fk_waitlist_offers_waitlist_entry_id FOREIGN KEY (tenant_id, waitlist_entry_id) REFERENCES
        waitlist_entries (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_waitlist_offers_slot_hold_id FOREIGN KEY (tenant_id, slot_hold_id) REFERENCES slot_holds
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_waitlist_offers_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES
        appointments (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_waitlist_offers_accepted ON waitlist_offers (tenant_id, slot_hold_id) WHERE "
    "status IN ('accepted', 'confirmed')",
    "CREATE INDEX ix_waitlist_offers_expiry ON waitlist_offers (expires_at) WHERE status = 'sent'",
    """
CREATE TABLE no_show_scores (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    appointment_id uuid NOT NULL,
    model_version text NOT NULL,
    score numeric(5,4) NOT NULL,
    band text NOT NULL,
    features_doc jsonb NOT NULL DEFAULT '{}',
    reason_codes text[] NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_no_show_scores PRIMARY KEY (id),
    CONSTRAINT uq_no_show_scores_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_no_show_scores_appointment_model UNIQUE (tenant_id, appointment_id, model_version),
    CONSTRAINT ck_no_show_scores_band CHECK (band IN ('low', 'medium', 'high')),
    CONSTRAINT ck_no_show_scores_features_doc CHECK (octet_length(features_doc::text) <= 65536),
    CONSTRAINT ck_no_show_scores_reason_codes CHECK (cardinality(reason_codes) <= 20),
    CONSTRAINT ck_no_show_scores_score CHECK (score BETWEEN 0 AND 1),
    CONSTRAINT ck_no_show_scores_text CHECK (char_length(model_version) BETWEEN 1 AND 100),
    CONSTRAINT fk_no_show_scores_appointment_id FOREIGN KEY (tenant_id, appointment_id) REFERENCES
        appointments (tenant_id, id) ON DELETE CASCADE
)""",
    """
CREATE TABLE display_devices (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL DEFAULT current_tenant_id(),
    branch_id uuid NOT NULL,
    department_id uuid,
    name text NOT NULL,
    rooms text[] NOT NULL DEFAULT '{}',
    pairing_code_hash bytea,
    pairing_expires_at timestamptz,
    device_token_hash bytea,
    paired_at timestamptz,
    last_seen_at timestamptz,
    status text NOT NULL DEFAULT 'pairing',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid,
    updated_by uuid,
    version integer NOT NULL DEFAULT 1,
    CONSTRAINT pk_display_devices PRIMARY KEY (id),
    CONSTRAINT uq_display_devices_tenant_id_id UNIQUE (tenant_id, id),
    CONSTRAINT ck_display_devices_rooms CHECK (cardinality(rooms) <= 100),
    CONSTRAINT ck_display_devices_status CHECK (status IN ('pairing', 'active', 'revoked')),
    CONSTRAINT ck_display_devices_hashes CHECK (octet_length(pairing_code_hash) = 32 AND
        octet_length(device_token_hash) = 32),
    CONSTRAINT ck_display_devices_version CHECK (version >= 1),
    CONSTRAINT ck_display_devices_text CHECK (char_length(name) BETWEEN 1 AND 120),
    CONSTRAINT fk_display_devices_branch_id FOREIGN KEY (tenant_id, branch_id) REFERENCES branches
        (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_display_devices_department_id FOREIGN KEY (tenant_id, department_id) REFERENCES
        departments (tenant_id, id) ON DELETE RESTRICT
)""",
    "CREATE UNIQUE INDEX ux_display_devices_token ON display_devices (device_token_hash) WHERE "
    "device_token_hash IS NOT NULL",
)


def _create_slot_guards(where: Target) -> None:
    """A slot is taken by one appointment (the keys of appointments) or by one waitlist hold (the key of
    slot_holds). No key spans the two tables, so each side locks the doctor and then looks at the other.

    The lock lasts until commit, and in READ COMMITTED every query of a volatile function has its own
    snapshot, so the check sees what the previous holder of the lock committed. In a stricter isolation level
    it would not, so the functions refuse to run there. SQLSTATE 23P01 and the constraint name are what the
    booking service maps to "slot taken". A hold is converted before its appointment is inserted, so an
    accepted offer does not block itself; approved overbookings are outside the guard on both sides.
    """
    doctor_lock = """
    -- The CHECK on the times rejects the row next, with its own name.
    IF NEW.end_time <= NEW.start_time THEN
        RETURN NEW;
    END IF;
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION USING ERRCODE = '25000',
            MESSAGE = TG_NAME || ': a slot can be taken in a READ COMMITTED transaction only';
    END IF;
    PERFORM pg_advisory_xact_lock(
        hashtextextended(NEW.tenant_id::text || ':' || NEW.doctor_id::text, 0)
    );"""
    op.execute(
        f"""
CREATE FUNCTION {where.schema}.guard_appointment_slot() RETURNS trigger LANGUAGE plpgsql
SET search_path = '' AS $$
BEGIN
    IF NEW.is_overbook
        OR NEW.status NOT IN ('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter')
    THEN
        RETURN NEW;
    END IF;{doctor_lock}
    IF EXISTS (
        SELECT FROM {where.schema}.slot_holds AS held
         WHERE held.tenant_id = NEW.tenant_id AND held.doctor_id = NEW.doctor_id
           AND held.status = 'active' AND held.kind = 'waitlist'
           AND tstzrange(held.start_time, held.end_time) && tstzrange(NEW.start_time, NEW.end_time)
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '23P01', CONSTRAINT = TG_NAME, TABLE = TG_TABLE_NAME,
            MESSAGE = 'the slot is held for a waitlisted patient';
    END IF;
    RETURN NEW;
END $$"""
    )
    op.execute(
        f"""
CREATE FUNCTION {where.schema}.guard_slot_hold() RETURNS trigger LANGUAGE plpgsql
SET search_path = '' AS $$
BEGIN
    IF NEW.status <> 'active' OR NEW.kind <> 'waitlist' THEN
        RETURN NEW;
    END IF;{doctor_lock}
    IF EXISTS (
        SELECT FROM {where.schema}.appointments AS booked
         WHERE booked.tenant_id = NEW.tenant_id AND booked.doctor_id = NEW.doctor_id
           AND booked.status IN ('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter')
           AND NOT booked.is_overbook
           AND tstzrange(booked.start_time, booked.end_time) && tstzrange(NEW.start_time, NEW.end_time)
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '23P01', CONSTRAINT = TG_NAME, TABLE = TG_TABLE_NAME,
            MESSAGE = 'the slot is booked';
    END IF;
    RETURN NEW;
END $$"""
    )
    op.execute(
        f"REVOKE ALL ON FUNCTION {where.schema}.guard_appointment_slot(), {where.schema}.guard_slot_hold() "
        "FROM PUBLIC"
    )
    op.execute(
        "CREATE TRIGGER appointments_slot_guard BEFORE INSERT "
        "OR UPDATE OF status, doctor_id, start_time, end_time, is_overbook ON appointments "
        f"FOR EACH ROW EXECUTE FUNCTION {where.schema}.guard_appointment_slot()"
    )
    op.execute(
        "CREATE TRIGGER slot_holds_guard BEFORE INSERT "
        "OR UPDATE OF status, kind, doctor_id, start_time, end_time ON slot_holds "
        f"FOR EACH ROW EXECUTE FUNCTION {where.schema}.guard_slot_hold()"
    )


def _refuse_unknown_branch(bind: Connection) -> None:
    """Appointments without a branch, per tenant that does not have exactly one branch. Counts only."""
    unknown = 0
    for tenant_id in tenant_ids(bind):
        with as_tenant(bind, tenant_id):
            found = bind.execute(WITHOUT_BRANCH).one()
        if found.branches != 1:
            unknown += found.appointments
    if unknown:
        raise RuntimeError(
            f"0017 upgrade refused: {unknown} appointment(s) have no branch and belong to tenants with no "
            "branch or several. Set their branch first; this revision does not choose one."
        )


def upgrade() -> None:
    where = target()
    bind = op.get_bind()
    _refuse_unknown_branch(bind)
    tenants = tenant_ids(bind)
    with step_by_step(op.get_context(), where.schema, "upgrade", "0016", revision):
        steps = Steps(revision, "upgrade", where)
        steps.run("appointments columns", "ALTER TABLE appointments " + ", ".join(APPOINTMENT_COLUMNS))
        steps.add_checks(APPOINTMENT_CHECKS)
        steps.replace_checks(WIDER_SOURCE)
        for name, key in APPOINTMENT_INDEXES.items():
            steps.build_index(name, "appointments", key)
        for tenant_id in tenants:
            run_backfill(bind, BRANCHES, tenant_id=tenant_id)
        steps.set_not_null("appointments", "branch_id")
        steps.add_foreign_keys(APPOINTMENT_KEYS)
    create_tables(where, TABLE_DDL, TABLES, append_only=APPEND_ONLY)
    _create_slot_guards(where)
    steps.add_foreign_keys([SCAN_SHARE_TOKEN])
    steps.report()


def downgrade() -> None:
    where = target()
    bind = op.get_bind()
    unknown_source = count_rows(bind, {"appointments": f"source NOT IN ({PHASE1_SOURCES})"})
    if unknown_source:
        raise RuntimeError(
            f"0017 downgrade refused: {unknown_source['appointments']} appointment(s) have a source that "
            "Phase 1 does not know. No flag overrides this."
        )
    in_use = {"appointments": COLUMNS_IN_USE} if has_column(bind, "appointments", NEW_COLUMNS[0]) else {}
    refuse_data_loss(revision, {**in_use, **dict.fromkeys(TABLES, "true")})
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0016"):
        steps = Steps(revision, "downgrade", where)
        steps.replace_checks(PHASE1_SOURCE)
        steps.drop_constraint("appointments", "ck_appointments_branch_id_not_null")
        for name in APPOINTMENT_INDEXES:
            steps.drop_index(name)
    op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    op.execute("DROP TRIGGER IF EXISTS appointments_slot_guard ON appointments")
    op.execute("ALTER TABLE scan_share_tokens DROP CONSTRAINT IF EXISTS fk_scan_share_tokens_queue_token_id")
    drop_tables(revision, TABLES, in_use=in_use)
    op.execute("DROP FUNCTION IF EXISTS guard_appointment_slot(), guard_slot_hold()")
    # The checks and keys on these columns go with them.
    op.execute(
        "ALTER TABLE appointments ALTER COLUMN branch_id DROP NOT NULL, "
        + ", ".join(f"DROP COLUMN IF EXISTS {column}" for column in NEW_COLUMNS)
    )
    steps.report()
