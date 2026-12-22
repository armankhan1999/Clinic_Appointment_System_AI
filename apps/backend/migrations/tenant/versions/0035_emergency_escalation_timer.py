"""The emergency escalation timer (E01-S06-T02; data LLD 3.2 scheduled_jobs, backend LLD 8.5).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py). No table changes.

An emergency alert that nobody acknowledges escalates after the setting `emergency.escalation_minutes`
(E01-S06-AC3). Its one-off timer is a scheduled_jobs row of the new kind `emergency_escalation`.

1. ck_scheduled_jobs_job_kind allows `emergency_escalation` (built beside the old rule, then renamed, so the
   table is never without one).

Downgrade restores revision 0004's list. It stops, and changes nothing, while an emergency_escalation timer
exists: let them end or remove them first. No data is lost.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import target
from steps import Steps

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

KINDS_0004 = (
    "'handoff_sla', 'callback_sla', 'interrupt_expiry', 'complaint_ack_deadline', "
    "'complaint_resolve_deadline', 'journey_flag_response', 'journey_checkin_unanswered', "
    "'rights_request_deadline', 'breach_certin_clock', 'breach_board_clock', 'irdai_preauth_1h', "
    "'irdai_discharge_3h', 'delivery_fallback', 'teleconsult_doctor_not_joined', "
    "'teleconsult_video_meter_fallback', 'waitlist_offer_expiry', 'knowledge_question_response'"
)
WITH_ESCALATION = {
    "ck_scheduled_jobs_job_kind": (
        "scheduled_jobs",
        f"CHECK (job_kind IN ({KINDS_0004}, 'emergency_escalation'))",
    )
}
AS_0004 = {"ck_scheduled_jobs_job_kind": ("scheduled_jobs", f"CHECK (job_kind IN ({KINDS_0004}))")}


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0034", revision):
        steps = Steps(revision, "upgrade", where)
        steps.replace_checks(WITH_ESCALATION)
    steps.report()


def downgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0034"):
        steps = Steps(revision, "downgrade", where)
        steps.replace_checks(AS_0004)
    steps.report()
