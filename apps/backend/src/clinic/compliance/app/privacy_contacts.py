"""The hospital's DPO, grievance officer and breach contact (E02-S01-T02, T03, AC3, AC5; backend LLD 7.3).

Every staff member may read them; the DPO and the chain admin change them after a fresh sign-in, and the
change is mailed to the old DPO address as well as the new one. A role is replaced, never
cleared: go-live needs a DPO email and a breach contact (`missing_contacts`, the 'Privacy contacts missing'
item of the onboarding checklist and the branch go-live gate). The collection's ETag is one more than the
sum of its rows' versions, which only grows because rows are never deleted here.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Final
from uuid import uuid7

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.compliance.app.privacy_mail import PrivacyMail
from clinic.compliance.domain.privacy import ContactRole, is_contact_role
from clinic.compliance.infra.models import PrivacyContact
from clinic.identity.app.access import HOSPITAL, StaffPrincipal
from clinic.identity.domain.permissions import Permission
from clinic.payments.app.common import require_fresh_sign_in
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.errors import PreconditionFailed
from clinic.shared.origin import Origin
from clinic.shared.ports import AuditEntry, AuditWriter
from clinic.shared.tenancy import current_tenant

log = structlog.get_logger(__name__)

# What go-live needs (E02-S01-AC3): someone to receive rights requests and someone to call about a breach.
REQUIRED: Final[tuple[ContactRole, ...]] = ("dpo", "breach_contact")
UNIQUE_VIOLATION: Final = "23505"


@dataclass(frozen=True, slots=True)
class Contact:
    role: ContactRole
    name: str
    email: str
    phone: str | None
    is_public: bool


@dataclass(frozen=True, slots=True)
class ContactsView:
    contacts: tuple[Contact, ...]
    version: int


class PrivacyContacts:
    def __init__(
        self, sessions: SessionSource, audit: AuditWriter, mail: PrivacyMail, *, step_up_max_age: timedelta
    ) -> None:
        self._sessions = sessions
        self._audit = audit
        self._mail = mail
        self._step_up_max_age = step_up_max_age

    async def read(self, principal: StaffPrincipal) -> ContactsView:
        principal.access.authorize(Permission.TENANT_READ, HOSPITAL)
        async with UnitOfWork(self._sessions, current_tenant()) as uow:
            return _view(await _rows(uow.session, lock=False))

    async def update(
        self,
        principal: StaffPrincipal,
        contacts: Mapping[ContactRole, Contact],
        expected_version: int,
        origin: Origin,
    ) -> ContactsView:
        principal.access.authorize(Permission.PRIVACY_CONTACTS_MANAGE, HOSPITAL)
        # Stored as the API normalises it, so a caller that skips the API cannot break the lower-case rule.
        contacts = {role: replace(c, email=c.email.strip().lower()) for role, c in contacts.items()}
        try:
            async with UnitOfWork(self._sessions, current_tenant()) as uow:
                await require_fresh_sign_in(
                    uow, principal, self._step_up_max_age, "Please sign in again to change the contacts."
                )
                rows = await _rows(uow.session, lock=True)
                if _version(rows.values()) != expected_version:
                    raise PreconditionFailed()
                before: dict[str, object] = {role: _image(row) for role, row in rows.items()}
                # Read under the lock: the DPO being replaced hears of it too, so a takeover is not silent.
                old_dpo = rows["dpo"].email if "dpo" in rows else None
                changed = []
                for role, contact in contacts.items():
                    row = rows.get(role)
                    if row is None:
                        row = PrivacyContact(
                            id=uuid7(),
                            role=role,
                            name=contact.name,
                            email=contact.email,
                            phone=contact.phone,
                            is_public=contact.is_public,
                        )
                        uow.session.add(row)
                        rows[role] = row
                    elif _image(row) != _image(contact):
                        row.name, row.email, row.phone = contact.name, contact.email, contact.phone
                        row.is_public = contact.is_public
                        row.version += 1
                    else:
                        continue
                    changed.append(role)
                await uow.session.flush()
                pending = None
                if changed:
                    # AuditWriter keeps hashes of these images only: no name, email or phone in audit_log.
                    self._audit.write(
                        uow.session,
                        AuditEntry(
                            action="privacy.contacts_changed",
                            entity_type="privacy_contacts",
                            entity_id=str(uow.context.tenant_id),
                            before=before,
                            after={str(role): _image(row) for role, row in rows.items()},
                            args={"roles": sorted(changed)},
                            ip=origin.ip,
                            user_agent=origin.user_agent,
                        ),
                    )
                    pending = await self._mail.prepare(
                        uow, "privacy contacts", principal.display_name, also_to=(old_dpo,)
                    )
                view = _view(rows)
        except IntegrityError as exc:
            if getattr(exc.orig, "sqlstate", None) != UNIQUE_VIOLATION:
                raise
            raise PreconditionFailed() from exc  # another change added the same role meanwhile
        if pending is not None:
            await self._mail.send(pending)
            log.info("privacy_contacts_changed", roles=sorted(changed))
        return view


async def missing_contacts(session: AsyncSession) -> tuple[ContactRole, ...]:
    """The required roles with no contact yet, for the tenant in the session's context (E02-S01-AC3)."""
    present = set(await session.scalars(select(PrivacyContact.role).where(PrivacyContact.role.in_(REQUIRED))))
    return tuple(role for role in REQUIRED if role not in present)


async def _rows(session: AsyncSession, *, lock: bool) -> dict[ContactRole, PrivacyContact]:
    if lock:
        # Row locks cover existing contacts only; this also serialises a hospital's first save of a role.
        key = f"privacy_contacts:{current_tenant().tenant_id}"
        await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    query = select(PrivacyContact).order_by(PrivacyContact.role, PrivacyContact.id)
    found = await session.scalars(query.with_for_update() if lock else query)
    rows: dict[ContactRole, PrivacyContact] = {}
    for row in found:
        if is_contact_role(row.role):  # always, by ck_privacy_contacts_role
            rows.setdefault(row.role, row)
    return rows


def _image(contact: Contact | PrivacyContact) -> dict[str, object]:
    return {"name": contact.name, "email": contact.email, "phone": contact.phone, "public": contact.is_public}


def _version(rows: Iterable[PrivacyContact]) -> int:
    return 1 + sum(row.version for row in rows)


def _view(rows: Mapping[ContactRole, PrivacyContact]) -> ContactsView:
    return ContactsView(
        tuple(
            Contact(role, row.name, row.email, row.phone, row.is_public) for role, row in sorted(rows.items())
        ),
        _version(rows.values()),
    )
