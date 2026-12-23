"""A booking hold keeps a slot for the person confirming it (backend LLD 7.3 and 7.4 POST /slot-holds;
E03-S07, E06-S03; data LLD 3.6 slot_holds).

Expand revision, run as clinic_migrator with search_path set to the tenant schema (env.py). slot_holds gets a
fifth kind, `booking`: the few minutes between choosing a time and Confirm. It has no appointment until the
booking converts it, like a waitlist hold, so it carries the slot guard itself:

1. ck_slot_holds_kind and ck_slot_holds_bound take `booking` (replaced beside the old ones, so the table is
   never without the rule; added NOT VALID, then validated, rule M-5).
2. ex_slot_holds_no_overlap covers active booking holds as well as waitlist holds: no two of them overlap for
   one doctor. Dropped and added again in one transaction, so no moment allows two; slot_holds is locked for
   the GiST build under the 3 s lock timeout (rule M-3). Every existing row passes: no booking hold exists.
3. guard_appointment_slot() and guard_slot_hold() (revision 0017) treat a booking hold as taking its slot
   until it expires: an appointment cannot be inserted over an unexpired active booking hold, and a booking
   hold cannot be placed over an appointment. A hold past its expiry no longer blocks a booking before the
   sweep marks it expired; the hold service expires the doctor's lapsed holds before placing a new one.
4. ux_slot_holds_booking_holder, built CONCURRENTLY: one active booking hold per holder (created_by), so
   concurrent requests of one holder cannot keep several slots and block a doctor's calendar (security
   review). No row matches it yet.

Downgrade refuses, with counts only, while a booking hold exists (overridden with -x allow_data_loss=0040,
which deletes them: they are minutes-long holds, and a converted one's appointment stays), then restores
0017's functions, the waitlist-only exclusion and the four kinds, and drops the index.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

from clinic.db.unfinished import step_by_step
from newtables import as_tenant, count_rows, refuse_data_loss, target, tenant_ids
from steps import Steps

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
PHASE = "expand"

BOOKING_HOLDS = {"slot_holds": "kind = 'booking'"}
ONE_PER_HOLDER = "ux_slot_holds_booking_holder"
ONE_PER_HOLDER_KEY = "(tenant_id, created_by) WHERE status = 'active' AND kind = 'booking'"
NEW_CHECKS = {
    "ck_slot_holds_kind": (
        "slot_holds",
        "CHECK (kind IN ('payment', 'his', 'waitlist', 'overbook', 'booking'))",
    ),
    "ck_slot_holds_bound": (
        "slot_holds",
        "CHECK (kind IN ('waitlist', 'overbook', 'booking') OR appointment_id IS NOT NULL)",
    ),
}
OLD_CHECKS = {
    "ck_slot_holds_kind": ("slot_holds", "CHECK (kind IN ('payment', 'his', 'waitlist', 'overbook'))"),
    "ck_slot_holds_bound": (
        "slot_holds",
        "CHECK (kind IN ('waitlist', 'overbook') OR appointment_id IS NOT NULL)",
    ),
}
NEW_EXCLUSION = (
    "ALTER TABLE slot_holds ADD CONSTRAINT ex_slot_holds_no_overlap EXCLUDE USING gist (tenant_id WITH =, "
    "doctor_id WITH =, tstzrange(start_time, end_time) WITH &&) "
    "WHERE (status = 'active' AND kind IN ('waitlist', 'booking'))"
)
OLD_EXCLUSION = (
    "ALTER TABLE slot_holds ADD CONSTRAINT ex_slot_holds_no_overlap EXCLUDE USING gist (tenant_id WITH =, "
    "doctor_id WITH =, tstzrange(start_time, end_time) WITH &&) "
    "WHERE (status = 'active' AND kind = 'waitlist')"
)
DOCTOR_LOCK = """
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
# The new bodies. Revision 0017's are restored on the way down, character for character.
APPOINTMENT_GUARD = """
CREATE OR REPLACE FUNCTION {s}.guard_appointment_slot() RETURNS trigger LANGUAGE plpgsql
SET search_path = '' AS $$
BEGIN
    IF NEW.is_overbook
        OR NEW.status NOT IN ('pending_payment', 'pending_his', 'booked', 'booked_pay_at_counter')
    THEN
        RETURN NEW;
    END IF;{lock}
    IF EXISTS (
        SELECT FROM {s}.slot_holds AS held
         WHERE held.tenant_id = NEW.tenant_id AND held.doctor_id = NEW.doctor_id
           AND held.status = 'active' AND {held}
           AND tstzrange(held.start_time, held.end_time) && tstzrange(NEW.start_time, NEW.end_time)
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '23P01', CONSTRAINT = TG_NAME, TABLE = TG_TABLE_NAME,
            MESSAGE = '{message}';
    END IF;
    RETURN NEW;
END $$"""
HOLD_GUARD = """
CREATE OR REPLACE FUNCTION {s}.guard_slot_hold() RETURNS trigger LANGUAGE plpgsql
SET search_path = '' AS $$
BEGIN
    IF NEW.status <> 'active' OR {skip} THEN
        RETURN NEW;
    END IF;{lock}
    IF EXISTS (
        SELECT FROM {s}.appointments AS booked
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
NEW_GUARD = {
    "held": "(held.kind = 'waitlist' OR (held.kind = 'booking' AND held.expires_at > now()))",
    "message": "the slot is held",
    "skip": "NEW.kind NOT IN ('waitlist', 'booking')",
}
OLD_GUARD = {
    "held": "held.kind = 'waitlist'",
    "message": "the slot is held for a waitlisted patient",
    "skip": "NEW.kind <> 'waitlist'",
}


def _guards(s: str, parts: dict[str, str]) -> tuple[str, str]:
    return (
        APPOINTMENT_GUARD.format(s=s, lock=DOCTOR_LOCK, held=parts["held"], message=parts["message"]),
        HOLD_GUARD.format(s=s, lock=DOCTOR_LOCK, skip=parts["skip"]),
    )


def upgrade() -> None:
    where = target()
    with step_by_step(op.get_context(), where.schema, "upgrade", "0039", revision):
        steps = Steps(revision, "upgrade", where)
        steps.replace_checks(NEW_CHECKS)
        steps.run(
            "ex_slot_holds_no_overlap covers booking holds",
            "ALTER TABLE slot_holds DROP CONSTRAINT IF EXISTS ex_slot_holds_no_overlap",
            NEW_EXCLUSION,
        )
        steps.run(
            "slot guards know booking holds",
            *_guards(where.schema, NEW_GUARD),
        )
        steps.build_index(ONE_PER_HOLDER, "slot_holds", ONE_PER_HOLDER_KEY, unique=True)
    steps.report()


def downgrade() -> None:
    where = target()
    refuse_data_loss(revision, BOOKING_HOLDS)
    bind = op.get_bind()
    if count_rows(bind, BOOKING_HOLDS):  # only with the override: one tenant at a time (rule M-13)
        for tenant_id in tenant_ids(bind):
            with as_tenant(bind, tenant_id):
                bind.execute(text("DELETE FROM slot_holds WHERE kind = 'booking'"))
    with step_by_step(op.get_context(), where.schema, "downgrade", revision, "0039"):
        steps = Steps(revision, "downgrade", where)
        steps.drop_index(ONE_PER_HOLDER)
        steps.run(
            "slot guards for waitlist holds only",
            *_guards(where.schema, OLD_GUARD),
        )
        steps.run(
            "ex_slot_holds_no_overlap for waitlist holds only",
            "ALTER TABLE slot_holds DROP CONSTRAINT IF EXISTS ex_slot_holds_no_overlap",
            OLD_EXCLUSION,
        )
        steps.replace_checks(OLD_CHECKS)
    steps.report()
