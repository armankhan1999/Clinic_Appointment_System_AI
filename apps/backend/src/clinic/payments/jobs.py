"""The payments jobs (backend LLD 8.5; E19-S01-T03, E19-S02-T04, E19-S03-T03, E19-S07-T01).

They are listed with the release's jobs (`clinic.entrypoints.jobs`), which the scheduler and the worker both
read. The scheduler only starts runs and never connects them; the worker connects its payment services
(`clinic.payments.wiring`) before it consumes, as it does the clinic notices. All four finish money already in
flight, so a suspended tenant keeps them (D-72):

- `holds.expire`, every minute: unpaid intents past their expiry end and their holds are released.
- `payments.link_cancel_retry`, every 5 minutes: link cancels the gateway has not confirmed are asked again.
- `payments.poll_pending`, every 15 minutes: open intents are asked for a capture no webhook brought, refunds
  never sent, or sent without an answer, are sent again, and Pending ones are asked for their state.
- `gateway_tokens.refresh`, daily at 03:00 local: tokens are refreshed 30 days before they expire, and a
  disconnected account's webhook secret is retired once nothing can be paid or settled through it.
"""

from datetime import datetime, time

import structlog

from clinic.payments.wiring import PaymentServices
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.jobs import Daily, Every, Job

log = structlog.get_logger(__name__)


class PaymentJobs:
    def __init__(self) -> None:
        self._services: PaymentServices | None = None

    def connect(self, services: PaymentServices) -> None:
        self._services = services

    @property
    def jobs(self) -> tuple[Job, ...]:
        return (
            Job("holds.expire", Every(minutes=1), "compliance", self._expire),
            Job("payments.link_cancel_retry", Every(minutes=5), "compliance", self._retry_link_cancels),
            Job("payments.poll_pending", Every(minutes=15), "compliance", self._poll_pending),
            Job("gateway_tokens.refresh", Daily(time(3, 0)), "compliance", self._refresh_tokens),
        )

    def _connected(self) -> PaymentServices:
        if self._services is None:
            raise RuntimeError("the payments jobs were not connected to their services")
        return self._services

    async def _expire(self, uow: UnitOfWork, now: datetime) -> int:
        return await self._connected().intents.expire_due(uow, now)

    async def _retry_link_cancels(self, uow: UnitOfWork, now: datetime) -> int:
        return await self._connected().intents.retry_link_cancels(uow, now)

    async def _poll_pending(self, uow: UnitOfWork, now: datetime) -> int:
        services = self._connected()
        found = await services.poller.poll(uow, now)
        resend = await services.refunds.poll(uow, now)
        for refund_id in resend:
            await services.refunds.dispatch(uow.context, refund_id)
        return found + len(resend)

    async def _refresh_tokens(self, uow: UnitOfWork, now: datetime) -> int:
        services = self._connected()
        refreshed = await services.accounts.refresh_due(uow, now)
        return refreshed + await services.accounts.retire_webhook_secrets(uow, now)
