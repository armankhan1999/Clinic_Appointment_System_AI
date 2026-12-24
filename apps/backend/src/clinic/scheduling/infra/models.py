"""Tables of the scheduling context (data LLD 3.6), created by tenant revision 0017. The appointment itself
is Phase 1's `clinic.db.models.Appointment`. The key of `HisSlot.connector_id` comes with revision 0026,
which creates connectors (rule M-15).
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, Index, Numeric, SmallInteger, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from clinic.db.models import Base
from clinic.db.profiles import AppendOnlyRow, MutableRow, TenantRow, mutable_keys, tenant_fk


class SlotHold(MutableRow, Base):
    """A hold on a doctor's slot: payment window, HIS hold, waitlist offer, overbooking, or the minutes from
    choosing a time to Confirm (kind `booking`, revision 0040) (data LLD 3.6).

    Two active waitlist or booking holds of a doctor never overlap (ex_slot_holds_no_overlap), and a trigger
    keeps one from overlapping an appointment; an unexpired booking hold keeps appointments off its slot."""

    __tablename__ = "slot_holds"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("released_by", "staff_users"),
        CheckConstraint("end_time > start_time", name="times"),
        CheckConstraint(
            "kind IN ('waitlist', 'overbook', 'booking') OR appointment_id IS NOT NULL", name="bound"
        ),
        CheckConstraint("kind IN ('payment', 'his', 'waitlist', 'overbook', 'booking')", name="kind"),
        CheckConstraint(
            "release_reason IS DISTINCT FROM 'staff_withdrew' OR released_by IS NOT NULL",
            name="staff_release",
        ),
        CheckConstraint("status IN ('active', 'converted', 'released', 'expired')", name="status"),
        CheckConstraint(
            "release_reason IN ('expired', 'confirm_lapsed', 'patient_declined', 'staff_withdrew', "
            "'his_rejected', 'payment_failed', 'converted')",
            name="release_reason",
        ),
        CheckConstraint(
            "char_length(his_hold_ref) BETWEEN 1 AND 255 AND char_length(idempotency_key) BETWEEN 1 AND 255",
            name="text",
        ),
        Index(
            "ux_slot_holds_appointment",
            "tenant_id",
            "appointment_id",
            unique=True,
            postgresql_where=text("status = 'active' AND appointment_id IS NOT NULL"),
        ),
        Index("ux_slot_holds_idempotency", "tenant_id", "idempotency_key", unique=True),
        Index("ix_slot_holds_expiry", "expires_at", postgresql_where=text("status = 'active'")),
        # Revision 0040: one active booking hold per holder, so one holder cannot block a calendar.
        Index(
            "ux_slot_holds_booking_holder",
            "tenant_id",
            "created_by",
            unique=True,
            postgresql_where=text("status = 'active' AND kind = 'booking'"),
        ),
    )

    branch_id: Mapped[uuid.UUID]
    doctor_id: Mapped[uuid.UUID]
    start_time: Mapped[datetime]
    end_time: Mapped[datetime]
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    appointment_id: Mapped[uuid.UUID | None]
    expires_at: Mapped[datetime]
    his_hold_ref: Mapped[str | None]
    his_hold_expires_at: Mapped[datetime | None]
    idempotency_key: Mapped[str]
    release_reason: Mapped[str | None]
    released_by: Mapped[uuid.UUID | None]


class HisSlot(TenantRow, Base):
    """Read-only copy of the HIS's free slots, for search (data LLD 3.6)."""

    __tablename__ = "his_slots"
    __table_args__ = (
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("connector_id", "connectors"),
        CheckConstraint("status IN ('free', 'held', 'booked', 'blocked')", name="status"),
        CheckConstraint("octet_length(his_content_hash) = 32", name="his_content_hash"),
        CheckConstraint("end_time > start_time", name="times"),
        CheckConstraint("char_length(his_slot_ref) BETWEEN 1 AND 255", name="text"),
        Index("ux_his_slots_slot", "tenant_id", "doctor_id", "start_time", unique=True),
        Index(
            "ix_his_slots_search",
            "tenant_id",
            "branch_id",
            "start_time",
            postgresql_where=text("status = 'free'"),
        ),
    )

    connector_id: Mapped[uuid.UUID]
    branch_id: Mapped[uuid.UUID]
    doctor_id: Mapped[uuid.UUID]
    start_time: Mapped[datetime]
    end_time: Mapped[datetime]
    his_slot_ref: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'free'"))
    synced_at: Mapped[datetime] = mapped_column(server_default=func.now())
    his_content_hash: Mapped[bytes | None]


class QueueToken(MutableRow, Base):
    """One OPD visit in the live queue, with the timestamps behind the wait-time KPIs (data LLD 3.6)."""

    __tablename__ = "queue_tokens"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("appointment_id", "appointments"),
        tenant_fk("patient_id", "patients"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("transferred_from_id", "queue_tokens"),
        CheckConstraint("(kind = 'priority') = (priority_reason IS NOT NULL)", name="priority"),
        CheckConstraint(
            "started_by_role IS NULL OR started_by_role IN ('consultant', 'resident', 'junior_doctor')",
            name="started_by",
        ),
        CheckConstraint(
            "(eta_low_min IS NULL) = (eta_high_min IS NULL) AND (eta_low_min IS NULL OR "
            "(eta_low_min >= 0 AND eta_high_min >= eta_low_min))",
            name="eta",
        ),
        CheckConstraint("updates_sent >= 0", name="updates"),
        CheckConstraint("kind IN ('appointment', 'walk_in', 'priority')", name="kind"),
        CheckConstraint(
            "priority_reason IN ('elderly', 'disability', 'pregnancy', 'emergency_referral')",
            name="priority_reason",
        ),
        CheckConstraint(
            "status IN ('waiting', 'called', 'in_consultation', 'completed', 'skipped', 'no_show', "
            "'transferred', 'cancelled')",
            name="status",
        ),
        CheckConstraint(
            "consultant_started_source IN ('doctor_tap', 'his', 'correction')",
            name="consultant_started_source",
        ),
        CheckConstraint(
            "sequence_no >= 1 AND last_update_position >= 1 AND last_update_eta_low_min >= 0 AND "
            "last_update_eta_high_min >= last_update_eta_low_min",
            name="numbers",
        ),
        CheckConstraint(
            "char_length(token_label) BETWEEN 1 AND 20 AND char_length(room) BETWEEN 1 AND 40 AND "
            "char_length(eta_method) BETWEEN 1 AND 100",
            name="text",
        ),
        Index("ux_queue_tokens_label", "tenant_id", "branch_id", "service_date", "token_label", unique=True),
        Index(
            "ux_queue_tokens_appointment",
            "tenant_id",
            "appointment_id",
            unique=True,
            postgresql_where=text("appointment_id IS NOT NULL"),
        ),
        Index(
            "ix_queue_tokens_doctor_history",
            "tenant_id",
            "doctor_id",
            "service_date",
            postgresql_where=text("completed_at IS NOT NULL"),
        ),
        Index("ix_queue_tokens_live", "tenant_id", "branch_id", "service_date", "doctor_id", "status"),
    )

    branch_id: Mapped[uuid.UUID]
    department_id: Mapped[uuid.UUID | None]
    doctor_id: Mapped[uuid.UUID | None]
    appointment_id: Mapped[uuid.UUID | None]
    patient_id: Mapped[uuid.UUID]
    service_date: Mapped[date]
    token_label: Mapped[str]
    sequence_no: Mapped[int]
    kind: Mapped[str]
    priority_reason: Mapped[str | None]
    status: Mapped[str] = mapped_column(server_default=text("'waiting'"))
    arrived_opd_at: Mapped[datetime]
    called_at: Mapped[datetime | None]
    pre_assessment_at: Mapped[datetime | None]
    consultant_started_at: Mapped[datetime | None]
    consultant_started_source: Mapped[str | None]
    completed_at: Mapped[datetime | None]
    prioritised_at: Mapped[datetime | None]  # a priority override; priority tokens are called in this order
    transferred_from_id: Mapped[uuid.UUID | None]
    room: Mapped[str | None]
    started_by_role: Mapped[str | None]
    eta_low_min: Mapped[int | None] = mapped_column(SmallInteger)
    eta_high_min: Mapped[int | None] = mapped_column(SmallInteger)
    eta_method: Mapped[str | None]
    eta_computed_at: Mapped[datetime | None]
    updates_sent: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    last_update_position: Mapped[int | None] = mapped_column(SmallInteger)
    last_update_eta_low_min: Mapped[int | None] = mapped_column(SmallInteger)
    last_update_eta_high_min: Mapped[int | None] = mapped_column(SmallInteger)
    updates_opted_out_at: Mapped[datetime | None]


class QueueEvent(AppendOnlyRow, Base):
    """Append-only history of a queue token (data LLD 3.6)."""

    __tablename__ = "queue_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        tenant_fk("queue_token_id", "queue_tokens"),
        CheckConstraint("event <> 'corrected' OR reason IS NOT NULL", name="correction"),
        CheckConstraint(
            "event IN ('arrived', 'called', 'recalled', 'skipped', 'pre_assessment', 'started', "
            "'completed', 'transferred', 'corrected')",
            name="event",
        ),
        CheckConstraint(
            "char_length(actor) BETWEEN 1 AND 100 AND char_length(reason) BETWEEN 1 AND 500", name="text"
        ),
        Index("ix_queue_events_token", "tenant_id", "queue_token_id", "occurred_at"),
    )

    queue_token_id: Mapped[uuid.UUID]
    event: Mapped[str]
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now())
    actor: Mapped[str]
    old_value: Mapped[datetime | None]
    new_value: Mapped[datetime | None]
    reason: Mapped[str | None]


class DoctorDelay(MutableRow, Base):
    """A doctor running late on a day (data LLD 3.6)."""

    __tablename__ = "doctor_delays"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("branch_id", "branches"),
        CheckConstraint(
            "reason_code IN ('running_late', 'emergency', 'surgery', 'break', 'other')", name="reason_code"
        ),
        CheckConstraint("delay_minutes BETWEEN 5 AND 480", name="delay_minutes"),
        Index(
            "ix_doctor_delays_active",
            "tenant_id",
            "branch_id",
            "service_date",
            postgresql_where=text("cleared_at IS NULL"),
        ),
    )

    doctor_id: Mapped[uuid.UUID]
    branch_id: Mapped[uuid.UUID]
    service_date: Mapped[date]
    delay_minutes: Mapped[int] = mapped_column(SmallInteger)
    reason_code: Mapped[str]
    announced_by: Mapped[uuid.UUID]
    announced_at: Mapped[datetime] = mapped_column(server_default=func.now())
    cleared_at: Mapped[datetime | None]


class WaitlistEntry(MutableRow, Base):
    """A patient waiting for an earlier slot (data LLD 3.6)."""

    __tablename__ = "waitlist_entries"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("patient_id", "patients"),
        tenant_fk("account_holder_id", "account_holders"),
        tenant_fk("branch_id", "branches"),
        tenant_fk("doctor_id", "doctors"),
        tenant_fk("department_id", "departments"),
        tenant_fk("source_appointment_id", "appointments"),
        CheckConstraint("doctor_id IS NOT NULL OR department_id IS NOT NULL", name="target"),
        CheckConstraint("latest_date >= earliest_date", name="dates"),
        CheckConstraint(
            "day_parts <@ ARRAY['morning', 'afternoon', 'evening'] AND cardinality(day_parts) "
            "BETWEEN 1 AND 3",
            name="day_parts",
        ),
        CheckConstraint("status IN ('active', 'offered', 'booked', 'expired', 'cancelled')", name="status"),
        Index(
            "ix_waitlist_entries_match",
            "tenant_id",
            "branch_id",
            "doctor_id",
            "earliest_date",
            postgresql_where=text("status = 'active'"),
        ),
    )

    patient_id: Mapped[uuid.UUID]
    account_holder_id: Mapped[uuid.UUID]
    branch_id: Mapped[uuid.UUID]
    doctor_id: Mapped[uuid.UUID | None]
    department_id: Mapped[uuid.UUID | None]
    earliest_date: Mapped[date]
    latest_date: Mapped[date]
    day_parts: Mapped[list[str]] = mapped_column(server_default=text("'{morning,afternoon,evening}'::text[]"))
    source_appointment_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(server_default=text("'active'"))
    priority: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))


class WaitlistOffer(MutableRow, Base):
    """An offer of a freed slot to a waitlisted patient; the first Accept wins (data LLD 3.6)."""

    __tablename__ = "waitlist_offers"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("waitlist_entry_id", "waitlist_entries", ondelete="CASCADE"),
        tenant_fk("slot_hold_id", "slot_holds"),
        tenant_fk("appointment_id", "appointments"),
        CheckConstraint(
            "(status = 'confirmed') = (confirmed_at IS NOT NULL AND appointment_id IS NOT NULL) AND "
            "(status NOT IN ('accepted', 'confirmed', 'lapsed') OR accepted_at IS NOT NULL)",
            name="confirmed",
        ),
        CheckConstraint(
            "status IN ('pending', 'sent', 'accepted', 'confirmed', 'lapsed', 'declined', "
            "'expired', 'taken')",
            name="status",
        ),
        CheckConstraint("batch_no >= 1", name="batch_no"),
        Index(
            "ux_waitlist_offers_accepted",
            "tenant_id",
            "slot_hold_id",
            unique=True,
            postgresql_where=text("status IN ('accepted', 'confirmed')"),
        ),
        Index("ix_waitlist_offers_expiry", "expires_at", postgresql_where=text("status = 'sent'")),
    )

    waitlist_entry_id: Mapped[uuid.UUID]
    slot_hold_id: Mapped[uuid.UUID]
    batch_no: Mapped[int] = mapped_column(SmallInteger)
    sent_at: Mapped[datetime | None]
    expires_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"))
    accepted_at: Mapped[datetime | None]
    confirmed_at: Mapped[datetime | None]
    appointment_id: Mapped[uuid.UUID | None]


class NoShowScore(AppendOnlyRow, Base):
    """No-show risk per appointment and model version, append-only (data LLD 3.6)."""

    __tablename__ = "no_show_scores"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint(
            "tenant_id", "appointment_id", "model_version", name="uq_no_show_scores_appointment_model"
        ),
        tenant_fk("appointment_id", "appointments", ondelete="CASCADE"),
        CheckConstraint("band IN ('low', 'medium', 'high')", name="band"),
        CheckConstraint("octet_length(features_doc::text) <= 65536", name="features_doc"),
        CheckConstraint("cardinality(reason_codes) <= 20", name="reason_codes"),
        CheckConstraint("score BETWEEN 0 AND 1", name="score"),
        CheckConstraint("char_length(model_version) BETWEEN 1 AND 100", name="text"),
    )

    appointment_id: Mapped[uuid.UUID]
    model_version: Mapped[str]
    score: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    band: Mapped[str]
    features_doc: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    reason_codes: Mapped[list[str]] = mapped_column(server_default=text("'{}'::text[]"))


class DisplayDevice(MutableRow, Base):
    """A paired queue display screen (data LLD 3.6)."""

    __tablename__ = "display_devices"
    __table_args__ = (
        *mutable_keys(),
        tenant_fk("branch_id", "branches"),
        tenant_fk("department_id", "departments"),
        CheckConstraint("cardinality(rooms) <= 100", name="rooms"),
        CheckConstraint("status IN ('pairing', 'active', 'revoked')", name="status"),
        CheckConstraint(
            "octet_length(pairing_code_hash) = 32 AND octet_length(device_token_hash) = 32", name="hashes"
        ),
        CheckConstraint("char_length(name) BETWEEN 1 AND 120", name="text"),
        Index(
            "ux_display_devices_token",
            "device_token_hash",
            unique=True,
            postgresql_where=text("device_token_hash IS NOT NULL"),
        ),
    )

    branch_id: Mapped[uuid.UUID]
    department_id: Mapped[uuid.UUID | None]
    name: Mapped[str]
    rooms: Mapped[list[str]] = mapped_column(server_default=text("'{}'::text[]"))
    pairing_code_hash: Mapped[bytes | None]
    pairing_expires_at: Mapped[datetime | None]
    device_token_hash: Mapped[bytes | None]
    paired_at: Mapped[datetime | None]
    last_seen_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(server_default=text("'pairing'"))
