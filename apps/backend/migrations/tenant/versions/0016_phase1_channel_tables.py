"""Handoff tickets, notifications and emergency alerts for every channel, and the inbox view (data LLD 3.7,
4.1 rules M-3 to M-6, M-8, M-12; stories E10-S07, E11-S01, E12-S01).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py).

1. In one transaction: the new columns of the three Phase 1 tables. A ticket may have no patient yet (a
   contact not identified), and a notification no appointment or patient. Phase 1 code goes on writing what
   it wrote.
2. Step by step, under the mark of clinic.db.unfinished: the value lists grow, the new checks and foreign
   keys are validated, and the indexes are replaced without blocking writes. A patient still has at most one
   unresolved ticket; a claimed one now counts (same index name, which the services rely on). The rule "one
   cancellation notice per appointment" moves from a constraint to ux_notifications_once, because the new
   kinds may repeat for an appointment; the old constraint goes only when the new index is valid.
3. The view inbox_items (E12-S01): one row per item that waits for a person. security_invoker makes the
   reader's own tenant policy apply to every table behind it. It can only be read.

Downgrade: drops the view and the columns and restores the Phase 1 rules. It stops, with counts, while a
row uses what Phase 1 has no place for; -x allow_data_loss=0016 overrides it (rule M-12). Rows that break a
Phase 1 rule (a ticket without a patient) stop it even then: they must be dealt with first.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import LOCK_TIMEOUT, has_column, lock_tables, refuse_data_loss, run_together, target
from steps import Steps, tenant_key

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

# Constant defaults, so no table is rewritten.
ADD_COLUMNS = (
    """
ALTER TABLE handoff_tickets
    ALTER COLUMN patient_id DROP NOT NULL,
    ADD COLUMN conversation_id uuid,
    ADD COLUMN work_queue_id uuid,
    ADD COLUMN priority text NOT NULL DEFAULT 'normal',
    ADD COLUMN assigned_staff_user_id uuid,
    ADD COLUMN claimed_at timestamptz,
    ADD COLUMN sla_due_at timestamptz,
    ADD COLUMN sla_breached_at timestamptz,
    ADD COLUMN summary_id uuid""",
    """
ALTER TABLE notifications
    ALTER COLUMN appointment_id DROP NOT NULL,
    ALTER COLUMN patient_id DROP NOT NULL,
    ADD COLUMN account_holder_id uuid,
    ADD COLUMN staff_user_id uuid,
    ADD COLUMN channel text,
    ADD COLUMN fallback_chain text[] NOT NULL DEFAULT '{whatsapp,sms}',
    ADD COLUMN template_id uuid,
    ADD COLUMN variables_ct bytea,
    ADD COLUMN enc_key_version smallint,
    ADD COLUMN message_id uuid,
    ADD COLUMN idempotency_key text,
    ADD COLUMN urgency text NOT NULL DEFAULT 'normal',
    ADD COLUMN not_before timestamptz""",
    """
ALTER TABLE emergency_alerts
    ADD COLUMN account_holder_id uuid,
    ADD COLUMN conversation_id uuid,
    ADD COLUMN call_id uuid,
    ADD COLUMN trigger text NOT NULL DEFAULT 'phrase_match',
    ADD COLUMN matched_phrase_code text,
    ADD COLUMN escalation_level smallint NOT NULL DEFAULT 0,
    ADD COLUMN escalated_at timestamptz""",
)
# Their foreign keys, checks and indexes go with them.
DROP_COLUMNS = (
    """
ALTER TABLE handoff_tickets
    DROP COLUMN conversation_id, DROP COLUMN work_queue_id, DROP COLUMN priority,
    DROP COLUMN assigned_staff_user_id, DROP COLUMN claimed_at, DROP COLUMN sla_due_at,
    DROP COLUMN sla_breached_at, DROP COLUMN summary_id""",
    """
ALTER TABLE notifications
    DROP COLUMN account_holder_id, DROP COLUMN staff_user_id, DROP COLUMN channel, DROP COLUMN fallback_chain,
    DROP COLUMN template_id, DROP COLUMN variables_ct, DROP COLUMN enc_key_version, DROP COLUMN message_id,
    DROP COLUMN idempotency_key, DROP COLUMN urgency, DROP COLUMN not_before""",
    """
ALTER TABLE emergency_alerts
    DROP COLUMN account_holder_id, DROP COLUMN conversation_id, DROP COLUMN call_id, DROP COLUMN trigger,
    DROP COLUMN matched_phrase_code, DROP COLUMN escalation_level, DROP COLUMN escalated_at""",
)

WIDER_CHECKS = {
    "ck_handoff_tickets_reason": (
        "handoff_tickets",
        "CHECK (reason IN ('patient_requested', 'agent_failed', 'registration_conflict', "
        "'change_within_cutoff', 'other', 'his_unavailable', 'payment_issue', 'complaint', "
        "'identity_review', 'ai_disabled', 'low_confidence', 'emergency_followup'))",
    ),
    "ck_handoff_tickets_status": (
        "handoff_tickets",
        "CHECK (status IN ('open', 'claimed', 'resolved', 'cancelled'))",
    ),
    "ck_handoff_tickets_resolution": (
        "handoff_tickets",
        "CHECK (status IN ('open', 'claimed') OR resolved_at IS NOT NULL)",
    ),
    "ck_notifications_kind": (
        "notifications",
        "CHECK (kind IN ('clinic_cancelled', 'doctor_leave', 'booking_confirmed', 'reminder', "
        "'queue_update', 'delay_alert', 'waitlist_offer', 'payment_link', 'receipt', 'document_ready', "
        "'journey_step', 'survey', 'otp', 'complaint_update', 'referral_update', 'estimate', "
        "'insurance_update', 'staff_alert'))",
    ),
    "ck_notifications_status": (
        "notifications",
        "CHECK (status IN ('pending', 'sending', 'sent', 'delivered', 'read', 'failed', 'skipped'))",
    ),
    "ck_emergency_alerts_sender": (
        "emergency_alerts",
        "CHECK (patient_id IS NOT NULL OR telegram_user_id IS NOT NULL OR account_holder_id IS NOT NULL "
        "OR conversation_id IS NOT NULL OR call_id IS NOT NULL)",
    ),
}
PHASE1_CHECKS = {
    "ck_handoff_tickets_reason": (
        "handoff_tickets",
        "CHECK (reason IN ('patient_requested', 'agent_failed', 'registration_conflict', "
        "'change_within_cutoff', 'other'))",
    ),
    "ck_handoff_tickets_status": ("handoff_tickets", "CHECK (status IN ('open', 'resolved'))"),
    "ck_handoff_tickets_resolution": (
        "handoff_tickets",
        "CHECK (status = 'open' OR resolved_at IS NOT NULL)",
    ),
    "ck_notifications_kind": ("notifications", "CHECK (kind IN ('clinic_cancelled', 'doctor_leave'))"),
    "ck_notifications_status": ("notifications", "CHECK (status IN ('pending', 'sent', 'failed'))"),
    "ck_emergency_alerts_sender": (
        "emergency_alerts",
        "CHECK (patient_id IS NOT NULL OR telegram_user_id IS NOT NULL)",
    ),
}
NEW_CHECKS = {
    "ck_handoff_tickets_subject": (
        "handoff_tickets",
        "CHECK (patient_id IS NOT NULL OR conversation_id IS NOT NULL)",
    ),
    "ck_handoff_tickets_priority": ("handoff_tickets", "CHECK (priority IN ('normal', 'urgent'))"),
    "ck_notifications_staff_recipient": (
        "notifications",
        "CHECK (staff_user_id IS NULL OR (kind = 'staff_alert' AND account_holder_id IS NULL))",
    ),
    "ck_notifications_channel": (
        "notifications",
        "CHECK (channel IN ('whatsapp', 'telegram', 'sms', 'voice', 'email', 'webchat') AND fallback_chain "
        "<@ ARRAY['whatsapp', 'telegram', 'sms', 'voice', 'email', 'webchat'])",
    ),
    "ck_notifications_urgency": ("notifications", "CHECK (urgency IN ('normal', 'urgent'))"),
    "ck_notifications_key_version": (
        "notifications",
        "CHECK (enc_key_version >= 1 AND (variables_ct IS NULL OR enc_key_version IS NOT NULL))",
    ),
    "ck_notifications_text": ("notifications", "CHECK (char_length(idempotency_key) BETWEEN 1 AND 255)"),
    "ck_emergency_alerts_trigger": (
        "emergency_alerts",
        "CHECK (trigger IN ('phrase_match', 'classifier', 'voice_keyword', 'staff'))",
    ),
    "ck_emergency_alerts_escalation_level": ("emergency_alerts", "CHECK (escalation_level >= 0)"),
    # A code, never the patient's words.
    "ck_emergency_alerts_matched_phrase_code": (
        "emergency_alerts",
        "CHECK (matched_phrase_code ~ '^[a-z0-9][a-z0-9_.-]{0,59}$')",
    ),
}
# notifications.message_id has none: messages is partitioned, and its key includes created_at.
FOREIGN_KEYS = (
    tenant_key("handoff_tickets", "conversation_id", "conversations"),
    tenant_key("handoff_tickets", "work_queue_id", "work_queues"),
    tenant_key("handoff_tickets", "assigned_staff_user_id", "staff_users"),
    tenant_key("handoff_tickets", "summary_id", "interaction_summaries"),
    tenant_key("notifications", "account_holder_id", "account_holders"),
    tenant_key("notifications", "template_id", "message_templates"),
    tenant_key("notifications", "staff_user_id", "staff_users"),
    tenant_key("emergency_alerts", "account_holder_id", "account_holders"),
    tenant_key("emergency_alerts", "conversation_id", "conversations"),
    tenant_key("emergency_alerts", "call_id", "calls"),
)
ONE_PER_APPOINTMENT = "uq_notifications_appointment_id_kind"

INBOX_ITEMS = """
CREATE VIEW inbox_items WITH (security_invoker = true) AS
SELECT t.tenant_id, 'handoff' AS item_kind, t.id AS item_id, t.branch_id, t.work_queue_id,
       -- A ticket without a conversation comes from the Phase 1 assistant, which runs on Telegram only.
       coalesce(c.channel, 'telegram') AS channel, t.status, t.created_at AS waiting_since, t.sla_due_at,
       t.assigned_staff_user_id, c.account_holder_id, coalesce(t.patient_id, c.patient_id) AS patient_id
  FROM handoff_tickets t
  LEFT JOIN conversations c ON c.tenant_id = t.tenant_id AND c.id = t.conversation_id
 WHERE t.status IN ('open', 'claimed')
UNION ALL
SELECT c.tenant_id, 'conversation', c.id, c.branch_id, c.work_queue_id, c.channel, c.status,
       coalesce(c.last_inbound_at, c.created_at),
       c.last_inbound_at + make_interval(mins => q.sla_minutes), c.assigned_staff_user_id,
       c.account_holder_id, c.patient_id
  FROM conversations c
  LEFT JOIN work_queues q ON q.tenant_id = c.tenant_id AND q.id = c.work_queue_id
 WHERE c.status = 'waiting_staff'
   AND NOT EXISTS (
       SELECT 1 FROM handoff_tickets t
        WHERE t.tenant_id = c.tenant_id AND t.conversation_id = c.id AND t.status IN ('open', 'claimed')
   )
UNION ALL
SELECT x.tenant_id, 'call', x.id, l.branch_id, x.work_queue_id, 'voice', 'offered', x.offered_at,
       NULL::timestamptz, NULL::uuid, l.account_holder_id, NULL::uuid
  FROM call_transfers x
  JOIN calls l ON l.tenant_id = x.tenant_id AND l.id = x.call_id
 WHERE x.accepted_at IS NULL AND x.ended_at IS NULL
UNION ALL
SELECT b.tenant_id, 'callback', b.id, b.branch_id, b.work_queue_id, 'voice', b.status,
       coalesce(b.first_call_at, b.created_at), b.due_at, NULL::uuid, b.account_holder_id, b.patient_id
  FROM callbacks b
 WHERE b.status IN ('open', 'attempted')"""

# What Phase 1 has no place for, per table (rule M-12).
BEYOND_PHASE_1 = {
    "handoff_tickets": """
patient_id IS NULL OR conversation_id IS NOT NULL OR work_queue_id IS NOT NULL OR priority <> 'normal'
OR assigned_staff_user_id IS NOT NULL OR claimed_at IS NOT NULL OR sla_due_at IS NOT NULL
OR sla_breached_at IS NOT NULL OR summary_id IS NOT NULL OR status NOT IN ('open', 'resolved')
OR reason NOT IN ('patient_requested', 'agent_failed', 'registration_conflict', 'change_within_cutoff',
    'other')""",
    "notifications": """
appointment_id IS NULL OR patient_id IS NULL OR account_holder_id IS NOT NULL OR staff_user_id IS NOT NULL
OR channel IS NOT NULL OR fallback_chain <> '{whatsapp,sms}' OR template_id IS NOT NULL
OR variables_ct IS NOT NULL OR message_id IS NOT NULL OR idempotency_key IS NOT NULL OR urgency <> 'normal'
OR not_before IS NOT NULL OR status NOT IN ('pending', 'sent', 'failed')
OR kind NOT IN ('clinic_cancelled', 'doctor_leave')""",
    "emergency_alerts": """
account_holder_id IS NOT NULL OR conversation_id IS NOT NULL OR call_id IS NOT NULL
OR trigger <> 'phrase_match' OR matched_phrase_code IS NOT NULL OR escalation_level <> 0
OR escalated_at IS NOT NULL""",
}


def upgrade() -> None:
    where = target()
    # A run that stopped after this transaction finds the columns and goes on with the steps.
    if not has_column(op.get_bind(), "emergency_alerts", "escalated_at"):
        op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
        run_together(ADD_COLUMNS)
    with step_by_step(op.get_context(), where.schema, "upgrade", "0015", revision):
        steps = Steps(revision, "upgrade", where)
        steps.replace_checks(WIDER_CHECKS)
        steps.add_checks(NEW_CHECKS)
        steps.add_foreign_keys(FOREIGN_KEYS)
        steps.replace_index(
            "ux_handoff_tickets_open_per_patient",
            "handoff_tickets",
            "(tenant_id, patient_id) WHERE status IN ('open', 'claimed') AND patient_id IS NOT NULL",
            unique=True,
        )
        steps.build_index(
            "ix_handoff_tickets_queue", "handoff_tickets", "(tenant_id, work_queue_id, status, sla_due_at)"
        )
        steps.build_index("ix_handoff_tickets_branch", "handoff_tickets", "(tenant_id, branch_id, status)")
        steps.build_index(
            "ux_notifications_once",
            "notifications",
            "(tenant_id, appointment_id, kind) WHERE kind IN ('clinic_cancelled', 'doctor_leave')",
            unique=True,
        )
        steps.build_index(
            "ux_notifications_idempotency",
            "notifications",
            "(tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL",
            unique=True,
        )
        steps.drop_constraint("notifications", ONE_PER_APPOINTMENT)
        steps.replace_index(
            "ix_emergency_alerts_unacknowledged",
            "emergency_alerts",
            "(tenant_id, created_at) WHERE acknowledged_at IS NULL",
        )
    steps.report()
    op.execute(INBOX_ITEMS)
    # The default privileges treat a view as a table; reading it is all it allows.
    op.execute(f"REVOKE ALL ON inbox_items FROM {where.writers}")
    op.execute(f"GRANT SELECT ON inbox_items TO {where.writers}")


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, BEYOND_PHASE_1)
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0015"):
        steps = Steps(revision, "downgrade", where)
        steps.run("dropped inbox_items", "DROP VIEW IF EXISTS inbox_items")
        steps.replace_checks(PHASE1_CHECKS)
        steps.set_not_null("handoff_tickets", "patient_id")
        steps.set_not_null("notifications", "appointment_id")
        steps.set_not_null("notifications", "patient_id")
        steps.replace_index(
            "ux_handoff_tickets_open_per_patient",
            "handoff_tickets",
            "(patient_id) WHERE status = 'open'",
            unique=True,
        )
        steps.drop_index("ix_handoff_tickets_branch")
        if ONE_PER_APPOINTMENT not in steps.constraints():
            steps.build_index(ONE_PER_APPOINTMENT, "notifications", "(appointment_id, kind)", unique=True)
            steps.run(
                f"restored {ONE_PER_APPOINTMENT}",
                f"ALTER TABLE notifications ADD CONSTRAINT {ONE_PER_APPOINTMENT} "
                f"UNIQUE USING INDEX {ONE_PER_APPOINTMENT}",
            )
        steps.drop_index("ux_notifications_once")
        steps.replace_index(
            "ix_emergency_alerts_unacknowledged",
            "emergency_alerts",
            "(created_at) WHERE acknowledged_at IS NULL",
        )
    steps.report()
    lock_tables(tuple(BEYOND_PHASE_1))
    refuse_data_loss(revision, BEYOND_PHASE_1)  # again: rows may have come since the first count
    run_together(DROP_COLUMNS)
