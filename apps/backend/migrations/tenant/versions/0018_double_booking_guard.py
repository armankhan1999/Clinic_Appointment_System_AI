"""The double-booking guard covers every status that holds a slot, per tenant (data LLD 3.6, 4.7; E14, E19).

Expand revision for release R1, run as clinic_migrator with search_path set to the tenant schema (env.py).
It runs step by step under the mark of clinic.db.unfinished, and the order is the safety of it: Phase 1's
guard is dropped last, when the new one is in force, so no moment allows two bookings of one slot.

1. ux_appointments_slot_active, built concurrently.
2. ex_appointments_no_overlap. An exclusion constraint can be neither NOT VALID nor attached to an index, so
   appointments is locked for the GiST build; above 1 s on staging this step belongs in a maintenance window.
3. The status check takes the five new statuses, and a pending_payment row must say when its hold ends.
4. ix_appointments_active_start replaces ix_appointments_booked_start_time.
5. ux_appt_doctor_start_booked and ex_appt_no_overlap are dropped.

None of it can fail on existing rows: they have Phase 1 statuses only, and the old guard already keeps their
`booked` rows apart. The booking service knows the old and the new names since the release before (rule M-10).

Downgrade: the same in reverse, the old guard first. It refuses, with counts only, while an appointment has a
status or an approved overbooking that the old guard cannot express. No flag overrides that.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

from clinic.db.unfinished import step_by_step
from newtables import count_rows, target
from steps import Steps

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

SLOT_INDEX = (
    "(tenant_id, doctor_id, start_time) WHERE status IN "
    "('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter') AND NOT is_overbook"
)
NO_OVERLAP = (
    "EXCLUDE USING gist (tenant_id WITH =, doctor_id WITH =, tstzrange(start_time, end_time) WITH &&) "
    "WHERE (status IN ('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter') "
    "AND NOT is_overbook)"
)
ACTIVE_START = (
    "(tenant_id, start_time) "
    "WHERE status IN ('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter')"
)
STATUS = {
    "ck_appointments_status": (
        "appointments",
        "CHECK (status IN ('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter', 'completed', "
        "'no_show', 'cancelled', 'hold_expired', 'his_rejected'))",
    )
}
HOLD = {
    "ck_appointments_hold": (
        "appointments",
        "CHECK (status <> 'pending_payment' OR hold_expires_at IS NOT NULL)",
    )
}

# As 0001 and 0005 left them.
OLD_SLOT_INDEX = "(tenant_id, doctor_id, start_time) WHERE status = 'booked'"
OLD_NO_OVERLAP = (
    "EXCLUDE USING gist (doctor_id WITH =, tstzrange(start_time, end_time) WITH &&) WHERE (status = 'booked')"
)
OLD_STATUS = {
    "ck_appointments_status": (
        "appointments",
        "CHECK (status IN ('booked', 'cancelled', 'completed', 'no_show'))",
    )
}
BEYOND_OLD_GUARD = "status NOT IN ('booked', 'cancelled', 'completed', 'no_show') OR is_overbook"


def _add_exclusion(steps: Steps, name: str, definition: str) -> None:
    if name not in steps.constraints():
        steps.run(f"added {name}", f"ALTER TABLE appointments ADD CONSTRAINT {name} {definition}")


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0017", revision):
        steps = Steps(revision, "upgrade", where)
        steps.build_index("ux_appointments_slot_active", "appointments", SLOT_INDEX, unique=True)
        _add_exclusion(steps, "ex_appointments_no_overlap", NO_OVERLAP)
        steps.replace_checks(STATUS)
        steps.add_checks(HOLD)
        steps.build_index("ix_appointments_active_start", "appointments", ACTIVE_START)
        steps.drop_index("ix_appointments_booked_start_time")
        steps.drop_index("ux_appt_doctor_start_booked")
        steps.drop_constraint("appointments", "ex_appt_no_overlap")
    steps.report()


def downgrade() -> None:
    where = target()
    beyond = count_rows(op.get_bind(), {"appointments": BEYOND_OLD_GUARD})
    if beyond:
        raise RuntimeError(
            f"0018 downgrade refused: {beyond['appointments']} appointment(s) have a Phase 2 status or are "
            "approved overbookings, which the Phase 1 guard cannot express. No flag overrides this."
        )
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0017"):
        steps = Steps(revision, "downgrade", where)
        steps.build_index("ux_appt_doctor_start_booked", "appointments", OLD_SLOT_INDEX, unique=True)
        _add_exclusion(steps, "ex_appt_no_overlap", OLD_NO_OVERLAP)
        steps.replace_checks(OLD_STATUS)
        steps.build_index(
            "ix_appointments_booked_start_time", "appointments", "(start_time) WHERE status = 'booked'"
        )
        steps.drop_index("ix_appointments_active_start")
        steps.drop_constraint("appointments", "ck_appointments_hold")
        steps.drop_index("ux_appointments_slot_active")
        steps.drop_constraint("appointments", "ex_appointments_no_overlap")
    steps.report()
