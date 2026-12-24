"""The mails that tell a hospital's finance managers a day stayed Not reconciled (E19-S08-AC4) or a gateway
account's token could not be renewed (E19-S01-AC4).

The recipients are the active staff members with a work email who hold the permission of that work
(`reconciliation.manage`, `payments.gateways.manage`) where the gateway account is: the whole hospital for
the hospital's account, or that branch for a branch's own account, exactly who may act on it in the console.
They are read in the transaction that records the outcome, and the mails go out after it commits, from the
platform's sender. A mail that cannot be handed over is logged and changes nothing: the rows are the record,
and the error lines `payments_reconciliation_not_reconciled` and `payments_gateway_refresh_failed` are what
SlotSense operations are alerted on.
"""

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Final

import structlog
from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import StaffUser
from clinic.identity.domain.permissions import Permission
from clinic.identity.infra.models import Membership, RolePermission
from clinic.identity.infra.staff_accounts import live_membership
from clinic.org.infra.models import Branch
from clinic.shared.mail import Mail, MailSender, MailUnavailableError

log = structlog.get_logger(__name__)

MAX_RECIPIENTS: Final = 50
# One notice's mails together, so a slow mail server never holds a job run for long (each mail has 5 s).
SEND_DEADLINE_S: Final = 30.0


@dataclass(frozen=True, slots=True)
class PendingNotice:
    recipients: tuple[str, ...] = field(repr=False)
    subject: str
    text: str


class FinanceNotice:
    def __init__(self, mail: MailSender) -> None:
        self._mail = mail

    async def not_reconciled(
        self, session: AsyncSession, branch_id: uuid.UUID | None, business_date: date, attempts: int
    ) -> PendingNotice:
        """To who manages reconciliation there (E19-S08-AC4): the day and where it belongs only; no payment,
        amount or patient detail travels by mail."""
        recipients = await self._recipients(session, branch_id, Permission.RECONCILIATION_MANAGE)
        where = await self._where(session, branch_id)
        day = business_date.strftime("%d %b %Y")
        return PendingNotice(
            recipients,
            f"Payments not reconciled: {day}",
            f"SlotSense AI could not read the settlement report of {where} for {day} after {attempts} "
            "attempts, so that day stays Not reconciled.\n\n"
            "Open Reconciliation in SlotSense AI to see the day. SlotSense operations have been alerted too.",
        )

    async def refresh_failed(self, session: AsyncSession, branch_id: uuid.UUID | None) -> PendingNotice:
        """To who may connect the account again (E19-S01-AC4)."""
        recipients = await self._recipients(session, branch_id, Permission.PAYMENTS_GATEWAYS_MANAGE)
        where = await self._where(session, branch_id)
        return PendingNotice(
            recipients,
            "Payment gateway needs to be connected again",
            f"The payment gateway refused to renew SlotSense AI's access to {where}, so online payments "
            "there stop and bookings follow the hospital's fallback rule.\n\n"
            "Open Payments settings in SlotSense AI and connect the account again. SlotSense operations have "
            "been alerted too.",
        )

    async def send(self, notice: PendingNotice) -> None:
        """Every recipient's mail within SEND_DEADLINE_S; a mail that fails or is left out is logged, never
        raised, because the notice follows a record that is already committed."""
        sent = 0
        try:
            async with asyncio.timeout(SEND_DEADLINE_S):
                for to in notice.recipients:
                    try:
                        await self._mail.send(Mail(to=to, subject=notice.subject, text=notice.text))
                        sent += 1
                    except MailUnavailableError:
                        log.warning("payments_finance_notice_failed", subject=notice.subject)
        except TimeoutError:
            log.warning("payments_finance_notice_failed", subject=notice.subject, reason="deadline")
        total = len(notice.recipients)
        log.info("payments_finance_notice_mailed", subject=notice.subject, sent=sent, recipients=total)

    async def _where(self, session: AsyncSession, branch_id: uuid.UUID | None) -> str:
        if branch_id is None:
            return "the hospital's payment gateway account"
        name = await session.scalar(select(Branch.name).where(Branch.id == branch_id))
        return f"the payment gateway account of {name or 'a branch'}"

    async def _recipients(
        self, session: AsyncSession, branch_id: uuid.UUID | None, permission: Permission
    ) -> tuple[str, ...]:
        """`Access.reaches` in SQL. A Phase 1 role never holds either permission: both are chain permissions
        that no branch template has (`identity.domain.grants.CHAIN_PERMISSIONS`)."""
        scope: ColumnElement[bool] = Membership.branch_id.is_(None)
        if branch_id is not None:
            scope = or_(scope, Membership.branch_id == branch_id)
        emails = await session.scalars(
            select(StaffUser.email)
            .join(Membership, Membership.staff_user_id == StaffUser.id)
            .join(RolePermission, RolePermission.role_id == Membership.role_id)
            .where(
                StaffUser.active.is_(True),
                StaffUser.email.is_not(None),
                live_membership(),
                RolePermission.permission_code == permission.value,
                Membership.department_id.is_(None),
                scope,
            )
            .distinct()
            .limit(MAX_RECIPIENTS)
        )
        return tuple(dict.fromkeys(email.lower() for email in emails if email))
