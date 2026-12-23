"""Administration behind the staff API (IMP-01..05, E6-S3, E6-S6, E7-S2-AC3). Every write is audited."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import TypeAdapter
from sqlalchemy import ColumnElement, Select, func, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import InstrumentedAttribute

from clinic.db.models import (
    Appointment,
    AuditLog,
    ClinicInfo,
    ClinicSettings,
    Doctor,
    DoctorLeave,
    Patient,
    StaffUser,
)
from clinic.domain.results import ResultCode
from clinic.identity.contracts import HOSPITAL, Permission, Place, StaffPrincipal, manages
from clinic.identity.infra.staff_sessions import SqlStaffSessions
from clinic.knowledge.app.answers import TOPIC_TAKEN, names_taken, stage_text_draft
from clinic.knowledge.domain.errors import SegregationOfDuties
from clinic.org.app.profiles import return_to_draft
from clinic.org.infra.models import DoctorBranch
from clinic.patients.app.phone_index import PhoneIndex
from clinic.payments.app.ending import end_open_intents
from clinic.platform.domain.settings import KEYS
from clinic.services.audit import AuditService
from clinic.services.availability import utc_now
from clinic.services.booking import constraint_name
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.notifications import queue_notice
from clinic.services.staff_auth import InvalidUsernameError, Role, StaffAuthService
from clinic.services.staff_ops import AppointmentOut, OperationRefusedError, appointment_rows
from clinic.services.staff_places import (
    appointments_within,
    branches_within,
    doctor_branches,
    doctors_within,
)
from clinic.shared.db import tenant_session
from clinic.shared.errors import Forbidden
from clinic.shared.events import DOCTOR_CHANGED, LEAVE_ADDED, TENANT_SETTINGS_CHANGED
from clinic.shared.outbox import DomainEvent, OutboxWriter
from clinic.shared.passwords import WeakPasswordError, hash_password
from clinic.shared.tenancy import current_tenant

SETTINGS_FIELDS = (
    "clinic_name",
    "phone",
    "address",
    "staff_hours_text",
    "timezone",
    "emergency_number",
    "emergency_phrases",
    "cutoff_minutes",
    "booking_window_days",
    "max_upcoming_per_patient",
    "max_per_doctor_per_day",
    "morning_end",
    "afternoon_end",
)

_APPOINTMENTS = TypeAdapter(list[AppointmentOut])  # 409 details carry the same shape as the preview
# The visits a doctor leave cancels: booked ones, ones booked to be paid at the counter, and pay-to-confirm
# holds, whose open payment link ends with them (E19-S02). A `pending_his` visit waits for E04-S04, which
# must release it at the HIS too.
_LEAVE_CANCELS = ("booked", "booked_pay_at_counter", "pending_payment")

# Rule M-10: Phase 1 and per-tenant key names mean the same refusal (data LLD 4.4). 0005 replaces the global
# user-name key with ux_staff_users_tenant_username and keeps uq_clinic_info_topic's name for its
# (tenant_id, topic) key; while 0021 swaps that for one per branch and language, the new key is called _t.
USERNAME_TAKEN_CONSTRAINTS = frozenset({"ux_staff_users_username_lower", "ux_staff_users_tenant_username"})
TOPIC_TAKEN_CONSTRAINTS = TOPIC_TAKEN


async def _page[M](
    session: AsyncSession,
    query: Select[M],
    order: tuple[ColumnElement[Any] | InstrumentedAttribute[Any], ...],
    page: int,
    page_size: int,
) -> tuple[list[M], int]:
    """One page of `query` plus the total row count (docs/api/staff-api.md: lists are paginated)."""
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    rows = await session.scalars(query.order_by(*order).offset((page - 1) * page_size).limit(page_size))
    return list(rows.all()), int(total or 0)


@dataclass(frozen=True)
class DoctorOut:
    id: UUID
    name: str
    specialty: str
    active: bool


@dataclass(frozen=True)
class StaffUserOut:
    id: UUID
    username: str
    display_name: str
    role: str
    active: bool
    locked_until: datetime | None


def _staff_user_out(user: StaffUser) -> StaffUserOut:
    """Phase 1's screens manage password accounts; an account without a username is the identity context's."""
    if user.username is None or user.role is None:
        raise OperationRefusedError(ResultCode.NOT_FOUND, "Staff user not found.")
    return StaffUserOut(user.id, user.username, user.display_name, user.role, user.active, user.locked_until)


def _refuse(message: str, *pointers: str, **details: Any) -> OperationRefusedError:
    return OperationRefusedError(ResultCode.VALIDATION_ERROR, message, details, pointers=pointers)


def _own_settings() -> Select[ClinicSettings]:
    return select(ClinicSettings).where(ClinicSettings.tenant_id == current_tenant().tenant_id)


_DOCTOR_FIELDS = ("name", "specialty", "active")


class AdminService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: ClinicSettingsService,
        auth: StaffAuthService,
        sessions: SqlStaffSessions,
        *,
        clock: Callable[[], datetime] = utc_now,
        phones: PhoneIndex | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings
        self._auth = auth
        self._sessions = sessions
        self._clock = clock
        self._phones = phones or PhoneIndex(None)  # opens a number kept sealed only, as the desk sees it

    # ---- doctors and schedules (IMP-01, E6-S3) -----------------------------------------------------

    async def create_doctor(self, principal: StaffPrincipal, name: str, specialty: str) -> DoctorOut:
        """The form has no branch: the doctor joins the caller's branch when there is exactly one."""
        reach = principal.access.authorize(Permission.DOCTORS_MANAGE)
        async with tenant_session(self._session_factory) as session:
            branches = await branches_within(session, reach)
            if len(branches) != 1 and not reach.everywhere:
                raise OperationRefusedError("CONFLICT", "Choose the branch this doctor works at first.")
            doctor = Doctor(name=name.strip(), specialty=specialty.strip(), name_entered_by=principal.user_id)
            session.add(doctor)
            await session.flush()
            if len(branches) == 1:
                session.add(DoctorBranch(doctor_id=doctor.id, branch_id=branches[0]))
            self._audit(session, principal, "doctor.create", {"doctor_id": str(doctor.id)})
            return DoctorOut(doctor.id, doctor.name, doctor.specialty, doctor.active)

    async def update_doctor(
        self, principal: StaffPrincipal, doctor_id: UUID, changes: dict[str, Any]
    ) -> DoctorOut:
        async with tenant_session(self._session_factory) as session:
            doctor = await self._whole_doctor(session, principal, Permission.DOCTORS_MANAGE, doctor_id)
            before = (doctor.name, doctor.specialty)
            was = {key: getattr(doctor, key) for key in _DOCTOR_FIELDS}
            for key in _DOCTOR_FIELDS:
                if key in changes and changes[key] is not None:
                    setattr(
                        doctor, key, changes[key].strip() if isinstance(changes[key], str) else changes[key]
                    )
            if doctor.name != before[0]:
                # The registration check vouches for the name: whoever enters it may not check it.
                doctor.name_entered_by = principal.user_id
            if (doctor.name, doctor.specialty) != before:
                # The name and specialty are profile content: this edit takes the profile's own path back to
                # draft, so it cannot change a published profile without review (security review, E09-S01).
                now = self._clock()
                return_to_draft(doctor, principal.user_id, now, clear_check=doctor.name != before[0])
                OutboxWriter(session, current_tenant()).add(
                    DomainEvent.of(DOCTOR_CHANGED, doctor.id, {"doctor_id": doctor.id, "changed_at": now})
                )
            # The fields sent and, separately, those changed: saving an unchanged value enters nothing.
            changed = sorted(key for key in _DOCTOR_FIELDS if getattr(doctor, key) != was[key])
            self._audit(
                session,
                principal,
                "doctor.update",
                {"doctor_id": str(doctor.id), "fields": sorted(changes), "changed": changed},
            )
            return DoctorOut(doctor.id, doctor.name, doctor.specialty, doctor.active)

    async def leaves(self, principal: StaffPrincipal, doctor_id: UUID) -> list[dict[str, Any]]:
        async with tenant_session(self._session_factory) as session:
            await self._doctor(session, principal, Permission.DOCTORS_MANAGE, doctor_id)
            rows = (
                await session.scalars(
                    select(DoctorLeave)
                    .where(DoctorLeave.doctor_id == doctor_id)
                    .order_by(DoctorLeave.leave_date)
                )
            ).all()
        return [
            {"id": r.id, "date": r.leave_date, "reason": r.reason, "branch_id": r.branch_id} for r in rows
        ]

    async def _booked_on(
        self, session: AsyncSession, doctor_id: UUID, day: date, branch_id: UUID | None
    ) -> list[Appointment]:
        view = await self._settings.get()
        start = datetime.combine(day, time.min, tzinfo=view.tz)
        return list(
            (
                await session.scalars(
                    select(Appointment)
                    .where(
                        Appointment.doctor_id == doctor_id,
                        Appointment.status.in_(_LEAVE_CANCELS),
                        Appointment.start_time >= start,
                        Appointment.start_time < start + timedelta(days=1),
                        true() if branch_id is None else Appointment.branch_id == branch_id,
                    )
                    .order_by(Appointment.start_time)
                    .with_for_update()
                )
            ).all()
        )

    async def preview_leave(
        self, principal: StaffPrincipal, doctor_id: UUID, day: date, branch_id: UUID | None = None
    ) -> list[AppointmentOut]:
        view = await self._settings.get()
        keys = await self._phones.keys()
        async with tenant_session(self._session_factory) as session:
            await self._leave_doctor(session, principal, doctor_id, branch_id)
            return await appointment_rows(
                session,
                await self._booked_on(session, doctor_id, day, branch_id),
                view,
                self._clock(),
                keys=keys,
            )

    async def create_leave(
        self,
        principal: StaffPrincipal,
        doctor_id: UUID,
        day: date,
        reason: str,
        confirm_affected: bool,
        branch_id: UUID | None = None,
    ) -> tuple[dict[str, Any], list[AppointmentOut]]:
        """E6-S3-AC3: affected bookings are listed first; once confirmed they are cancelled and notified.

        Without a branch the leave covers every branch (E01-S04-AC3), so the caller must manage them all;
        with one it covers that branch's bookings and needs only that branch.
        """
        view = await self._settings.get()
        now = self._clock()
        keys = await self._phones.keys()
        async with tenant_session(self._session_factory) as session:
            # FOR UPDATE, not a weaker lock: it waits for the bookings under way (lock order in booking.py).
            await self._leave_doctor(session, principal, doctor_id, branch_id)
            affected = await self._booked_on(session, doctor_id, day, branch_id)
            if affected and not confirm_affected:
                rows = await appointment_rows(session, affected, view, now, keys=keys)
                raise OperationRefusedError(
                    "CONFLICT",
                    f"{len(rows)} booked appointment(s) fall on that day. "
                    "Confirm to cancel them and notify patients.",
                    {"affected": _APPOINTMENTS.dump_python(rows, mode="json")},
                )
            # Under the doctor row lock: one leave per branch and day, and an all-branch leave alone on its
            # day (revision 0032 keys the first; the second is not expressible as a unique key).
            on_leave = set(
                (
                    await session.scalars(
                        select(DoctorLeave.branch_id).where(
                            DoctorLeave.doctor_id == doctor_id, DoctorLeave.leave_date == day
                        )
                    )
                ).all()
            )
            if on_leave and (branch_id is None or None in on_leave or branch_id in on_leave):
                raise OperationRefusedError("CONFLICT", "Leave is already recorded for that day.")
            leave = DoctorLeave(
                doctor_id=doctor_id,
                leave_date=day,
                branch_id=branch_id,
                reason=reason,
                created_by=principal.user_id,
            )
            session.add(leave)
            patients = {
                p.id: p
                for p in (
                    await session.scalars(
                        select(Patient).where(Patient.id.in_({a.patient_id for a in affected}))
                    )
                ).all()
            }
            for appointment in affected:
                appointment.status = "cancelled"
                appointment.cancelled_at = now
                appointment.cancelled_by_kind = "staff"
                appointment.cancel_reason = reason
                await end_open_intents(session, appointment.id, actor="staff")  # E19: no payment for it
                patient = patients[appointment.patient_id]
                if patient.telegram_user_id is not None and patient.deleted_at is None:
                    queue_notice(
                        session,
                        appointment_id=appointment.id,
                        patient_id=patient.id,
                        kind="doctor_leave",
                        reason=reason,
                        now=now,
                    )
            await session.flush()
            starts_at = datetime.combine(day, time.min, tzinfo=view.tz)
            OutboxWriter(session, current_tenant()).add(
                DomainEvent.of(
                    LEAVE_ADDED,
                    doctor_id,
                    {
                        "doctor_id": doctor_id,
                        "leave_id": leave.id,
                        "starts_at": starts_at,
                        "ends_at": starts_at + timedelta(days=1),
                    },
                )
            )
            self._audit(
                session,
                principal,
                "doctor.leave",
                {
                    "doctor_id": str(doctor_id),
                    "branch_id": None if branch_id is None else str(branch_id),
                    "cancelled": len(affected),
                },
            )
            cancelled = await appointment_rows(session, affected, view, now, keys=keys)
            saved = {"id": leave.id, "date": leave.leave_date, "reason": leave.reason, "branch_id": branch_id}
            return saved, cancelled

    async def delete_leave(self, principal: StaffPrincipal, doctor_id: UUID, leave_id: UUID) -> None:
        async with tenant_session(self._session_factory) as session:
            leave = await session.get(DoctorLeave, leave_id)
            if leave is None or leave.doctor_id != doctor_id:
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Leave not found.")
            await self._leave_doctor(session, principal, doctor_id, leave.branch_id)
            await session.delete(leave)
            self._audit(session, principal, "doctor.leave_delete", {"doctor_id": str(doctor_id)})

    @staticmethod
    async def _doctor(
        session: AsyncSession,
        principal: StaffPrincipal,
        permission: Permission,
        doctor_id: UUID,
        *,
        lock: bool = False,
    ) -> Doctor:
        """The doctor when the permission reaches a branch they work at; otherwise not found."""
        reach = principal.access.authorize(permission)
        query = select(Doctor).where(Doctor.id == doctor_id, doctors_within(reach))
        doctor = await session.scalar(query.with_for_update() if lock else query)
        if doctor is None:
            raise OperationRefusedError(ResultCode.NOT_FOUND, "Doctor not found.")
        return doctor

    async def _leave_doctor(
        self, session: AsyncSession, principal: StaffPrincipal, doctor_id: UUID, branch_id: UUID | None
    ) -> Doctor:
        """The doctor, locked, for a leave: one at every branch needs them all, one at a branch needs that one
        and a doctor who works there (another branch's is not found, as elsewhere)."""
        if branch_id is None:
            return await self._whole_doctor(session, principal, Permission.DOCTORS_SCHEDULE_MANAGE, doctor_id)
        if not principal.access.reaches(Permission.DOCTORS_SCHEDULE_MANAGE, Place(branch_id)):
            raise OperationRefusedError(ResultCode.NOT_FOUND, "Doctor not found.")
        doctor = await self._doctor(
            session, principal, Permission.DOCTORS_SCHEDULE_MANAGE, doctor_id, lock=True
        )
        if branch_id not in await doctor_branches(session, doctor_id):
            raise OperationRefusedError(ResultCode.NOT_FOUND, "Doctor not found.")
        return doctor

    async def _whole_doctor(
        self, session: AsyncSession, principal: StaffPrincipal, permission: Permission, doctor_id: UUID
    ) -> Doctor:
        """The doctor, locked, for a change that is felt at every branch they work at."""
        doctor = await self._doctor(session, principal, permission, doctor_id, lock=True)
        for branch_id in await doctor_branches(session, doctor_id):
            if not principal.access.reaches(permission, Place(branch_id)):
                raise Forbidden("This doctor also works at a branch that you do not manage.")
        return doctor

    # ---- FAQ (IMP-02): the hospital's answers, of no branch ------------------------------------------

    async def faq(self, principal: StaffPrincipal, page: int, page_size: int) -> tuple[list[ClinicInfo], int]:
        principal.access.authorize(Permission.ANSWERS_MANAGE, HOSPITAL)
        async with tenant_session(self._session_factory) as session:
            return await _page(session, select(ClinicInfo), (ClinicInfo.topic,), page, page_size)

    async def save_faq(
        self, principal: StaffPrincipal, entry_id: UUID | None, changes: dict[str, Any]
    ) -> ClinicInfo:
        """A new entry, or a change to an approved one, waits for someone other than its proposer before the
        assistant serves it (E10-S12-AC4): approved values stay served meanwhile. An entry never approved is
        not served, so its proposer edits it in place."""
        principal.access.authorize(Permission.ANSWERS_MANAGE, HOSPITAL)
        topic_taken = OperationRefusedError("CONFLICT", "Another entry already uses that topic.")
        async with tenant_session(self._session_factory) as session:
            if changes.get("topic") is not None:
                clash = select(ClinicInfo.id).where(ClinicInfo.topic == changes["topic"])
                if entry_id is not None:
                    clash = clash.where(ClinicInfo.id != entry_id)
                if await session.scalar(clash) is not None:
                    raise topic_taken
            names = [name for name in (changes.get("topic"), *(changes.get("aliases") or ())) if name]
            if taken := await names_taken(session, names, except_id=entry_id):
                raise OperationRefusedError(
                    "CONFLICT", f"Another entry already uses {', '.join(sorted(taken))}."
                )
            if entry_id is None:
                entry = ClinicInfo(
                    updated_by=principal.user_id, status="pending", proposed_by=principal.user_id, **changes
                )
                session.add(entry)
            else:
                found = await session.get(ClinicInfo, entry_id, with_for_update=True)
                if found is None:
                    raise OperationRefusedError(ResultCode.NOT_FOUND, "FAQ entry not found.")
                entry = found
                if entry.status == "pending":
                    # Only its proposer edits a new answer, so the approver is never one of its authors.
                    if entry.proposed_by != principal.user_id:
                        raise SegregationOfDuties(
                            "Someone else proposed this new answer: approve or remove it, then add your own."
                        )
                    for key, value in changes.items():
                        setattr(entry, key, value)
                    entry.version += 1  # an approval under the old If-Match is refused: it saw other text
                else:
                    await _propose_change(session, entry, changes, principal.user_id)
                entry.updated_by = principal.user_id
            try:
                await session.flush()
            except IntegrityError as exc:  # a concurrent save took the topic after the check above
                if constraint_name(exc) not in TOPIC_TAKEN_CONSTRAINTS:
                    raise
                raise topic_taken from exc
            await session.refresh(entry)
            self._audit(session, principal, "faq.save", {"topic": entry.topic, "status": entry.status})
            return entry

    async def delete_faq(self, principal: StaffPrincipal, entry_id: UUID) -> None:
        """An entry never approved goes at once; deleting an approved one waits for a second person."""
        principal.access.authorize(Permission.ANSWERS_MANAGE, HOSPITAL)
        async with tenant_session(self._session_factory) as session:
            entry = await session.get(ClinicInfo, entry_id, with_for_update=True)
            if entry is None:
                raise OperationRefusedError(ResultCode.NOT_FOUND, "FAQ entry not found.")
            if entry.status == "pending":
                await session.delete(entry)
                self._audit(session, principal, "faq.delete", {"topic": entry.topic})
                return
            entry.pending_change, entry.proposed_by = {"delete": True}, principal.user_id
            entry.version += 1
            self._audit(session, principal, "faq.delete_proposed", {"topic": entry.topic})

    # ---- settings (IMP-05) ---------------------------------------------------------------------------

    async def get_settings(self, principal: StaffPrincipal) -> dict[str, Any]:
        principal.access.authorize(Permission.SETTINGS_READ, HOSPITAL)
        async with tenant_session(self._session_factory) as session:
            row = await session.scalar(_own_settings())
        if row is None:
            raise OperationRefusedError(ResultCode.NOT_FOUND, "Clinic settings are missing; run the seed.")
        return {name: getattr(row, name) for name in SETTINGS_FIELDS}

    async def update_settings(self, principal: StaffPrincipal, changes: dict[str, Any]) -> dict[str, Any]:
        principal.access.authorize(Permission.SETTINGS_WRITE, HOSPITAL)
        async with tenant_session(self._session_factory) as session:
            row = await session.scalar(_own_settings().with_for_update())
            if row is None:
                raise OperationRefusedError(
                    ResultCode.NOT_FOUND, "Clinic settings are missing; run the seed."
                )
            merged = {name: changes.get(name, getattr(row, name)) for name in SETTINGS_FIELDS}
            try:
                ZoneInfo(merged["timezone"])
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise _refuse("Unknown time zone.", "/timezone", fields=["timezone"]) from exc
            if merged["morning_end"] >= merged["afternoon_end"]:
                raise _refuse(
                    "Morning must end before the afternoon ends.",
                    "/morning_end",
                    "/afternoon_end",
                    fields=["morning_end", "afternoon_end"],
                )
            changed = {name for name, value in changes.items() if getattr(row, name) != value}
            for name, value in changes.items():
                setattr(row, name, value)
            row.updated_by = principal.user_id
            if changed:
                row.version += 1  # a Phase 2 If-Match on these settings sees this change too
            self._audit(session, principal, "settings.update", {"fields": sorted(changes)})
            # The same event as the Phase 2 settings service, one per changed section: every process drops
            # its cached settings, so the next patient message uses the new emergency phrases.
            tenant = current_tenant()
            outbox = OutboxWriter(session, tenant)
            for section in sorted({key.section for key in KEYS if key.column in changed}):
                outbox.add(
                    DomainEvent.of(
                        TENANT_SETTINGS_CHANGED,
                        tenant.tenant_id,
                        {"scope": "tenant", "target_id": tenant.tenant_id, "section": section},
                    )
                )
        if changed:
            self._settings.invalidate(tenant.tenant_id)
        return await self.get_settings(principal)

    # ---- audit viewer (E7-S2-AC3, IMP-03) ------------------------------------------------------------

    async def audit(
        self, principal: StaffPrincipal, filters: dict[str, Any], page: int, page_size: int
    ) -> tuple[list[dict[str, Any]], int]:
        """`from` and `to` are whole days in the clinic time zone, both inclusive. An audit row names no
        branch, so only a role for the whole hospital reads them."""
        principal.access.authorize(Permission.AUDIT_READ, HOSPITAL)
        view = await self._settings.get()
        query = select(AuditLog)
        if filters.get("from"):
            query = query.where(AuditLog.ts >= datetime.combine(filters["from"], time.min, tzinfo=view.tz))
        if filters.get("to"):
            day_after = filters["to"] + timedelta(days=1)
            query = query.where(AuditLog.ts < datetime.combine(day_after, time.min, tzinfo=view.tz))
        for name in ("actor_type", "action", "patient_id"):
            if filters.get(name) is not None:
                query = query.where(getattr(AuditLog, name) == filters[name])
        async with tenant_session(self._session_factory) as session:
            rows, total = await _page(
                session, query, (AuditLog.ts.desc(), AuditLog.id.desc()), page, page_size
            )
        items = [
            {
                "id": r.id,
                "ts": r.ts,
                "actor_type": r.actor_type,
                "actor_id": r.actor_id,
                "patient_id": r.patient_id,
                "action": r.action,
                "args": r.args_json,
                "result": r.result,
                "latency_ms": r.latency_ms,
                "request_id": r.request_id,
            }
            for r in rows
        ]
        return items, total

    # ---- weekly metrics (E6-S6, GAP-24) --------------------------------------------------------------

    async def weekly_metrics(self, principal: StaffPrincipal, week_start: date) -> dict[str, Any]:
        """Appointments starting in the week (clinic time): source, cancellations, no-show rate per doctor.

        no_show_rate = no_show / (completed + no_show), and 0 when nobody attended or missed (E6-S6-AC2).
        """
        reach = principal.access.authorize(Permission.ANALYTICS_READ)
        view = await self._settings.get()
        start = datetime.combine(week_start, time.min, tzinfo=view.tz)
        end = start + timedelta(days=7)
        async with tenant_session(self._session_factory) as session:
            doctors = (
                await session.scalars(select(Doctor).where(doctors_within(reach)).order_by(Doctor.name))
            ).all()
            appointments = (
                await session.scalars(
                    select(Appointment).where(
                        Appointment.start_time >= start,
                        Appointment.start_time < end,
                        appointments_within(reach),
                    )
                )
            ).all()
        by_source = {"bot": 0, "staff": 0}
        cancellations = 0
        for a in appointments:
            by_source[a.source] = by_source.get(a.source, 0) + 1
            cancellations += a.status == "cancelled"
        per_doctor = []
        for d in doctors:
            completed = sum(1 for a in appointments if a.doctor_id == d.id and a.status == "completed")
            no_show = sum(1 for a in appointments if a.doctor_id == d.id and a.status == "no_show")
            seen = completed + no_show
            per_doctor.append(
                {
                    "doctor_id": d.id,
                    "name": d.name,
                    "completed": completed,
                    "no_show": no_show,
                    "no_show_rate": round(no_show / seen, 4) if seen else 0,
                }
            )
        return {
            "week_start": week_start,
            "bookings_by_source": by_source,
            "cancellations": cancellations,
            "per_doctor": per_doctor,
        }

    # ---- staff users (IMP-04): Phase 1's password accounts, each with a role for the whole hospital -----

    async def staff_users(
        self, principal: StaffPrincipal, page: int, page_size: int
    ) -> tuple[list[StaffUserOut], int]:
        principal.access.authorize(Permission.STAFF_READ, HOSPITAL)
        async with tenant_session(self._session_factory) as session:
            accounts = select(StaffUser).where(StaffUser.username.is_not(None), StaffUser.role.is_not(None))
            rows, total = await _page(session, accounts, (StaffUser.username,), page, page_size)
        return [_staff_user_out(user) for user in rows], total

    async def create_staff_user(
        self, principal: StaffPrincipal, username: str, display_name: str, role: Role, password: str
    ) -> StaffUserOut:
        principal.access.authorize(Permission.STAFF_MANAGE, HOSPITAL)
        principal.access.authorize(Permission.STAFF_ROLES_GRANT, HOSPITAL)
        try:
            user = await self._auth.create_user(
                username=username,
                display_name=display_name,
                role=role,
                password=password,
                actor_id=principal.user_id,
            )
        except (WeakPasswordError, InvalidUsernameError) as exc:
            field = "/password" if isinstance(exc, WeakPasswordError) else "/username"
            raise _refuse(str(exc), field) from exc
        except IntegrityError as exc:
            if constraint_name(exc) not in USERNAME_TAKEN_CONSTRAINTS:
                raise
            raise OperationRefusedError("CONFLICT", "That username is already taken.") from exc
        return _staff_user_out(user)

    async def update_staff_user(
        self, principal: StaffPrincipal, user_id: UUID, changes: dict[str, Any]
    ) -> StaffUserOut:
        """A new password, a new role and a switched-off account each end everything the person has open."""
        principal.access.authorize(Permission.STAFF_MANAGE, HOSPITAL)
        new_hash = None
        if changes.get("password"):
            try:
                new_hash = await hash_password(changes["password"])
            except WeakPasswordError as exc:
                raise _refuse(str(exc), "/password") from exc
        async with tenant_session(self._session_factory) as session:
            user = await session.get(StaffUser, user_id, with_for_update=True)
            if user is None:
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Staff user not found.")
            if user.id == principal.user_id and (
                changes.get("active") is False or changes.get("role") == "receptionist"
            ):
                raise OperationRefusedError("CONFLICT", "You cannot deactivate or demote your own account.")
            await self._check_account(
                session, principal, user.id, role_changes=changes.get("role") not in (None, user.role)
            )
            if new_hash is not None and await self._sessions.tenants_of(session, user.id):
                # One password opens every hospital this person works at, so no single hospital may set it.
                raise OperationRefusedError(
                    "CONFLICT",
                    "This person signs in with their work email. Only they can change that password.",
                )
            ending = None
            if new_hash is not None or changes.get("active") is False:
                ending = "admin"
            elif changes.get("role") not in (None, user.role):
                ending = "role_changed"
            for key in ("display_name", "role", "active"):
                if changes.get(key) is not None:
                    setattr(user, key, changes[key])
            if new_hash is not None:
                user.password_hash = new_hash
            if ending is not None:
                await self._sessions.revoke(session, user.id, ending)
            fields = sorted(k for k in changes if changes[k] is not None and k != "password")
            args = {"user_id": str(user.id), "fields": fields, "password_changed": new_hash is not None}
            self._audit(session, principal, "staff_user.update", args)
            return _staff_user_out(user)

    async def _check_account(
        self, session: AsyncSession, principal: StaffPrincipal, user_id: UUID, *, role_changes: bool
    ) -> None:
        """A new password is a way into the account, so nobody sets one for a person with a higher role."""
        account = await self._auth.account(session, user_id)
        if account is None or not account.has_memberships:
            return
        if not manages(principal.access, account.access):
            raise Forbidden("This person holds a role that you do not manage. Ask a chain admin.")
        if role_changes:
            raise OperationRefusedError("CONFLICT", "Change this person's roles in the staff list.")

    async def unlock_staff_user(self, principal: StaffPrincipal, user_id: UUID) -> StaffUserOut:
        principal.access.authorize(Permission.STAFF_MANAGE, HOSPITAL)
        async with tenant_session(self._session_factory) as session:
            user = await session.get(StaffUser, user_id, with_for_update=True)
            if user is None:
                raise OperationRefusedError(ResultCode.NOT_FOUND, "Staff user not found.")
            await self._check_account(session, principal, user.id, role_changes=False)
            user.locked_until, user.failed_attempts, user.first_failed_at = None, 0, None
            self._audit(session, principal, "staff_user.unlock", {"user_id": str(user.id)})
            return _staff_user_out(user)

    @staticmethod
    def _audit(session: AsyncSession, principal: StaffPrincipal, action: str, args: dict[str, Any]) -> None:
        AuditService.record(
            session,
            actor_type="staff",
            actor_id=str(principal.user_id),
            action=action,
            args=args,
            result="OK",
            patient_id=None,
            latency_ms=None,
        )


async def _propose_change(
    session: AsyncSession, entry: ClinicInfo, changes: dict[str, Any], author: UUID
) -> None:
    """Changes to an approved answer wait: text as a draft version, topic and aliases in pending_change."""
    if changes.get("answer") is not None and changes["answer"] != entry.answer:
        await stage_text_draft(session, entry, changes["answer"], author)
        entry.version += 1
    structural = {
        key: list(value) if key == "aliases" else value
        for key, value in changes.items()
        if key in ("topic", "aliases") and value is not None and value != getattr(entry, key)
    }
    if structural:
        entry.pending_change = {**structural}
        entry.proposed_by = author
        entry.version += 1
