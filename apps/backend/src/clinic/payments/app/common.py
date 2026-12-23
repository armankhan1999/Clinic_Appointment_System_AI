"""What the payments use cases share: the hospital's gateway account, its tokens for one call, the breaker in
front of every gateway call, and the fresh sign-in that money actions ask for (backend LLD 10.9, 10.12).

The breaker is per tenant and gateway account (E19-S10-AC4): five calls failing within 60 s, with none
succeeding, open it for 2 minutes; then one probe decides. One tenant's failing account never opens another
tenant's breaker. A gateway refusing a request as invalid is the caller's problem and counts as the gateway
being up. Breakers live in the process until Valkey is set up (D-69).
"""

import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Final

import structlog
from opentelemetry import metrics
from pydantic import SecretStr
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Appointment
from clinic.identity.app.access import StaffPrincipal
from clinic.patients.infra.models import FamilyLink
from clinic.payments.app.ports import GatewayCall, GatewayCallFailed, PaymentGateway
from clinic.payments.domain.errors import GatewayNotConnected, PaymentUnavailable
from clinic.payments.infra.models import PaymentGatewayAccount
from clinic.shared.crypto import Crypto, Field
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.errors import StepUpRequired
from clinic.shared.http import BreakerPolicy, CircuitBreaker

log = structlog.get_logger(__name__)

ACCESS_TOKEN: Final = Field("payment_gateway_accounts", "access_token_ct")
REFRESH_TOKEN: Final = Field("payment_gateway_accounts", "refresh_token_ct")
WEBHOOK_SECRET: Final = Field("payment_gateway_accounts", "webhook_secret_ct")
# E19-S10-AC1: five failures in 60 s with no success open the breaker for 2 minutes.
BREAKER: Final = BreakerPolicy(window_s=60.0, failure_ratio=1.0, min_calls=5, probe_s=120.0)
ATTEMPT_S: Final = 10.0  # one gateway call (LLD 10.9)


def actor_of(principal: StaffPrincipal) -> str:
    return f"staff:{principal.user_id}"


async def require_fresh_sign_in(
    uow: UnitOfWork, principal: StaffPrincipal, max_age: timedelta, message: str
) -> None:
    """Step-up (P3-S09): a sign-in proof no older than `max_age`, by the database's clock."""
    facts = principal.session
    proofs = [at for at in (facts.mfa_at, facts.reauth_at) if at] if facts else []
    now: datetime | None = await uow.session.scalar(select(func.now())) if proofs else None
    if not proofs or now is None or now - max(proofs) > max_age:
        raise StepUpRequired(message)


async def active_account(
    session: AsyncSession, branch_id: uuid.UUID | None, *, lock: bool = False
) -> PaymentGatewayAccount:
    """The account that collects for `branch_id`: the branch's own, else the hospital's. GATEWAY_NOT_CONNECTED
    when neither is active (E19-S01-AC5)."""
    query = (
        select(PaymentGatewayAccount)
        .where(
            PaymentGatewayAccount.status == "active",
            or_(PaymentGatewayAccount.branch_id == branch_id, PaymentGatewayAccount.branch_id.is_(None)),
        )
        .order_by(PaymentGatewayAccount.branch_id.is_(None), PaymentGatewayAccount.created_at)
        .limit(1)
    )
    found = await session.scalar(query.with_for_update() if lock else query)
    if found is None:
        raise GatewayNotConnected("No payment gateway is connected. Take the payment at the counter.")
    return found


async def holder_for(session: AsyncSession, appointment: Appointment) -> uuid.UUID | None:
    """Who hears about the appointment: whoever booked it, else the person's own account."""
    if appointment.booked_by_account_holder_id is not None:
        return appointment.booked_by_account_holder_id
    found: uuid.UUID | None = await session.scalar(
        select(FamilyLink.account_holder_id).where(
            FamilyLink.patient_id == appointment.patient_id,
            FamilyLink.relationship == "self",
            FamilyLink.status == "active",
        )
    )
    return found


class GatewayRunner:
    """The adapter, the keys to open an account's tokens, and the per-account breakers."""

    def __init__(
        self, gateway: PaymentGateway, crypto: Crypto, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.gateway = gateway
        self.crypto = crypto
        self._clock = clock
        self._breakers: dict[tuple[uuid.UUID, uuid.UUID], CircuitBreaker] = {}
        self._transitions = metrics.get_meter(__name__).create_counter(
            "payment_breaker_transitions", description="Payment gateway breaker changes per tenant account"
        )

    def breaker(self, tenant_id: uuid.UUID, account_id: uuid.UUID) -> CircuitBreaker:
        found = self._breakers.get((tenant_id, account_id))
        if found is None:
            found = CircuitBreaker(
                self.gateway.provider, str(account_id), BREAKER, self._clock, self._transitions
            )
            self._breakers[(tenant_id, account_id)] = found
        return found

    def is_open(self, tenant_id: uuid.UUID, account_id: uuid.UUID) -> bool:
        return self.breaker(tenant_id, account_id).state == "open"

    async def call_for(self, uow: UnitOfWork, account: PaymentGatewayAccount) -> GatewayCall:
        if account.access_token_ct is None:
            raise GatewayNotConnected("The payment gateway was disconnected. Connect it again.")
        keys = await self.crypto.keys(uow.context)
        token = keys.open_text(ACCESS_TOKEN, account.id, account.access_token_ct)
        return GatewayCall(account.id, account.merchant_account_id, SecretStr(token))

    async def run[T](
        self, tenant_id: uuid.UUID, account_id: uuid.UUID, operation: str, call: Callable[[], Awaitable[T]]
    ) -> T:
        """`call` through the account's breaker. An open breaker is PAYMENT_UNAVAILABLE without a call."""
        breaker = self.breaker(tenant_id, account_id)
        admission = breaker.admit(ATTEMPT_S)
        if admission is None:
            raise PaymentUnavailable(
                "The payment gateway is not answering. Please try again in a few minutes."
            )
        failed: bool | None = None
        try:
            result = await call()
        except GatewayCallFailed as error:
            failed = not error.rejected
            log.warning(
                "payment_gateway_call_failed",
                operation=operation,
                gateway_account_id=str(account_id),
                code=error.code,
                unknown=error.unknown,
            )
            raise
        else:
            failed = False
            return result
        finally:
            breaker.record(admission, failed=failed)

    async def attempt(
        self,
        tenant_id: uuid.UUID,
        account_id: uuid.UUID,
        operation: str,
        call: Callable[[], Awaitable[object]],
    ) -> bool:
        """`run` for a call made after our own change is committed, whose failure changes nothing of ours: an
        open breaker or a failed call is False, never an exception."""
        try:
            await self.run(tenant_id, account_id, operation, call)
        except GatewayCallFailed, PaymentUnavailable:
            return False
        return True
