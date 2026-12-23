"""The status poller of `payments.poll_pending` (E19-S03-T03: E19-S03-AC7; backend LLD 8.5, 10.9).

Every 15 minutes, for each open intent older than POLL_AFTER (the webhook's head start), the gateway is asked
for the payment of our reference. A capture it reports goes through the payments processor's capture rules
(`PaymentProcessor.apply_polled_capture`) in its own transaction, so a payment the webhook already recorded,
or records later, is applied once. Locks follow the processor's order: account, appointment, intent.

The tenant's silence, the seconds since its last stored (so verified) Razorpay webhook, is exported as
`payments_webhook_silence` per tenant. With an intent open for an hour and no webhook in that hour,
`payments_webhooks_silent` is logged at error, the line on-call alerts on: Razorpay disables a webhook that
fails for 24 hours, and the hospital's webhook or route may be wrong.
"""

import uuid
from datetime import datetime, timedelta
from functools import partial
from typing import Final

import structlog
from opentelemetry import metrics
from sqlalchemy import func, select

from clinic.db.models import WebhookInbox
from clinic.payments.app.common import GatewayRunner
from clinic.payments.app.ports import GatewayCallFailed, GatewayStatus
from clinic.payments.app.processing import PROVIDER, PaymentProcessor
from clinic.payments.domain.errors import PaymentUnavailable
from clinic.payments.domain.state_machine import OPEN_INTENT
from clinic.payments.infra.models import PaymentGatewayAccount, PaymentIntent
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork

log = structlog.get_logger(__name__)

POLL_AFTER: Final = timedelta(minutes=2)
POLL_BATCH: Final = 100
SILENT_AFTER: Final = timedelta(hours=1)


class IntentPoller:
    def __init__(self, router: SessionSource, runner: GatewayRunner, processor: PaymentProcessor) -> None:
        self._router = router
        self._runner = runner
        self._processor = processor
        self._silence = metrics.get_meter(__name__).create_gauge(
            "payments_webhook_silence",
            unit="s",
            description="Seconds since the tenant's last payment webhook",
        )

    async def poll(self, uow: UnitOfWork, now: datetime) -> int:
        """How many captures the gateway reported that no webhook had brought."""
        rows = (
            await uow.session.execute(
                select(PaymentIntent.id, PaymentIntent.gateway_account_id, PaymentIntent.created_at)
                .join(PaymentGatewayAccount, PaymentGatewayAccount.id == PaymentIntent.gateway_account_id)
                .where(
                    PaymentIntent.status.in_(OPEN_INTENT),
                    PaymentIntent.created_at <= now - POLL_AFTER,
                    PaymentGatewayAccount.access_token_ct.is_not(None),
                )
                .order_by(PaymentIntent.created_at)
                .limit(POLL_BATCH)
            )
        ).all()
        await self._watch_silence(uow, now, waiting_since=min((row[2] for row in rows), default=None))
        applied = 0
        for intent_id, account_id, _ in rows:
            status = await self._status(uow, account_id, intent_id)
            if status is None or not status.paid:
                continue
            async with UnitOfWork(self._router, uow.context) as own:
                account = await own.session.scalar(
                    select(PaymentGatewayAccount)
                    .where(PaymentGatewayAccount.id == account_id)
                    .with_for_update()
                )
                if account is not None and await self._processor.apply_polled_capture(
                    own, account, status, intent_id
                ):
                    applied += 1
                    log.warning("payment_capture_found_by_poll", intent_id=str(intent_id))
        return applied

    async def _status(
        self, uow: UnitOfWork, account_id: uuid.UUID, intent_id: uuid.UUID
    ) -> GatewayStatus | None:
        account = await uow.session.get(PaymentGatewayAccount, account_id)
        if account is None or account.access_token_ct is None:
            return None
        call = await self._runner.call_for(uow, account)
        fetch = partial(self._runner.gateway.fetch_by_reference, call, str(intent_id))
        try:
            return await self._runner.run(uow.context.tenant_id, account_id, "fetch_by_reference", fetch)
        except GatewayCallFailed, PaymentUnavailable:
            return None  # asked again at the next run

    async def _watch_silence(self, uow: UnitOfWork, now: datetime, *, waiting_since: datetime | None) -> None:
        last: datetime | None = await uow.session.scalar(
            select(func.max(WebhookInbox.received_at)).where(WebhookInbox.provider == PROVIDER)
        )
        tenant = str(uow.context.tenant_id)
        if last is not None:
            self._silence.set((now - last).total_seconds(), {"tenant_id": tenant})
        if waiting_since is None or now - waiting_since < SILENT_AFTER:
            return
        if last is None or now - last >= SILENT_AFTER:
            silent = None if last is None else int((now - last).total_seconds())
            log.error(
                "payments_webhooks_silent",
                silent_seconds=silent,
                after_seconds=int(SILENT_AFTER.total_seconds()),
            )
