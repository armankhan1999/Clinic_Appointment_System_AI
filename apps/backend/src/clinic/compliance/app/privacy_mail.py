"""The mail that tells a hospital's DPO and chain admins a privacy setting changed (E02-S01-AC5).

The recipients are read in the transaction of the change (the DPO contact as saved, the DPO address it
replaced, and every active chain admin of the whole hospital with a work email), so a changed DPO address
cannot hide its own change; the mails go out after it commits, from the platform's
sender. A mail that cannot be handed over is logged and does not undo the change: the audit row is the
record, the mail only a notice.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

import structlog
from sqlalchemy import select

from clinic.compliance.infra.models import PrivacyContact
from clinic.db.models import StaffUser
from clinic.identity.infra.models import Membership, Role
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.mail import Mail, MailSender, MailUnavailableError

log = structlog.get_logger(__name__)

CHAIN_ADMIN: Final = "chain_admin"
MAX_RECIPIENTS: Final = 50


@dataclass(frozen=True, slots=True)
class PendingNotice:
    recipients: tuple[str, ...] = field(repr=False)
    subject: str
    text: str


class PrivacyMail:
    def __init__(self, mail: MailSender) -> None:
        self._mail = mail

    async def prepare(
        self, uow: UnitOfWork, what: str, by: str, *, also_to: Iterable[str | None] = ()
    ) -> PendingNotice:
        """`what` names the setting, `by` the staff member's display name; neither holds patient data.
        `also_to` adds addresses read before the change, such as the DPO's old email when it is replaced."""
        return PendingNotice(
            await _recipients(uow, chain_admins=True, also_to=also_to),
            f"Privacy settings changed: {what}",
            f"{by} changed the hospital's {what} in SlotSense AI.\n\n"
            "The audit log has the before and after of the change. If you did not expect it, review it "
            "in the privacy settings and the audit log.",
        )

    async def deadline(
        self, uow: UnitOfWork, reference: str, day: int, due_at: datetime, *, chain_admins: bool
    ) -> PendingNotice:
        """A rights request open for `day` days (E02-S04-AC3): its reference and due date only, never who
        asked or about what."""
        return PendingNotice(
            await _recipients(uow, chain_admins=chain_admins),
            f"Rights request {reference} open for {day} days",
            f"Data rights request {reference} has been open for {day} days. The answer is due by "
            f"{due_at.date().isoformat()} (90 days from receipt).\n\n"
            "Open the rights desk in SlotSense AI to verify, decide or close it.",
        )

    async def send(self, notice: PendingNotice) -> None:
        sent = 0
        for to in notice.recipients:
            try:
                await self._mail.send(Mail(to=to, subject=notice.subject, text=notice.text))
                sent += 1
            except MailUnavailableError:
                log.warning("privacy_change_mail_failed", subject=notice.subject)
        log.info(
            "privacy_change_mailed", subject=notice.subject, sent=sent, recipients=len(notice.recipients)
        )


async def _recipients(
    uow: UnitOfWork, *, chain_admins: bool, also_to: Iterable[str | None] = ()
) -> tuple[str, ...]:
    """The DPO contact and, with `chain_admins`, every active chain admin of the whole hospital with a work
    email, read in `uow`'s transaction."""
    session = uow.session
    dpo = await session.scalars(
        select(PrivacyContact.email).where(PrivacyContact.role == "dpo").limit(MAX_RECIPIENTS)
    )
    admins: Iterable[str | None] = ()
    if chain_admins:
        admins = await session.scalars(
            select(StaffUser.email)
            .join(Membership, Membership.staff_user_id == StaffUser.id)
            .join(Role, Role.id == Membership.role_id)
            .where(
                Membership.status == "active",
                Membership.branch_id.is_(None),
                Membership.department_id.is_(None),
                (Role.code == CHAIN_ADMIN) | (Role.template_code == CHAIN_ADMIN),
                StaffUser.active.is_(True),
                StaffUser.email.is_not(None),
            )
            .distinct()
            .limit(MAX_RECIPIENTS)
        )
    return tuple(dict.fromkeys(email.lower() for email in (*also_to, *dpo, *admins) if email))
