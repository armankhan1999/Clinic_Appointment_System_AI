"""The payments context's services for a process (backend LLD 6.8, 10.9): the gateway adapter, its breakers
and the account, intent and refund services, for the staff API and the worker's jobs alike.

Tokens are opened with the tenant's data key, which `Crypto` unwraps per tenant from `tenant_data_keys`
through the KMS adapter (LOCAL_KMS_KEY or TENANT_KMS_KEY_REF), the same way the channels' outbound sender
opens a bot token in the worker.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.channels.app.outbound import Outbound
from clinic.config import AppRoleSettings
from clinic.payments.app.common import GatewayRunner
from clinic.payments.app.finance_notice import FinanceNotice
from clinic.payments.app.gateway_accounts import GatewayAccounts, OauthStates
from clinic.payments.app.intents import Intents
from clinic.payments.app.polling import IntentPoller
from clinic.payments.app.ports import PaymentGateway
from clinic.payments.app.processing import PaymentProcessor
from clinic.payments.app.reconciliation import Reconciliation
from clinic.payments.app.refunds import Refunds
from clinic.payments.app.rules import PaymentRules
from clinic.payments.infra.local_gateway import LocalGateway, NotConnectedGateway
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.infra.entitlements import SqlEntitlementStore
from clinic.services.availability import utc_now
from clinic.shared.api.pagination import Cursors
from clinic.shared.crypto import Crypto
from clinic.shared.mail import MailSender
from clinic.shared.ports import AuditWriter


@dataclass(frozen=True, slots=True)
class PaymentServices:
    runner: GatewayRunner
    accounts: GatewayAccounts
    intents: Intents
    refunds: Refunds
    rules: PaymentRules
    poller: IntentPoller
    reconciliation: Reconciliation


def payment_gateway(settings: AppRoleSettings) -> PaymentGateway:
    """The local gateway in development and tests (refused in production), otherwise none until the Razorpay
    partner adapter exists (E19-S01-T01)."""
    return LocalGateway() if settings.payments_gateway_adapter == "local" else NotConnectedGateway()


def payment_services(
    settings: AppRoleSettings,
    sessions: async_sessionmaker[AsyncSession],
    crypto: Crypto,
    audit: AuditWriter,
    outbound: Outbound | None,
    secret: bytes,
    *,
    step_up_max_age: timedelta,
    gateway: PaymentGateway | None = None,
    mail: MailSender | None = None,
    clock: Callable[[], datetime] = utc_now,
) -> PaymentServices:
    """`secret` signs the OAuth states and the list cursors. `mail`, in the worker, sends the finance
    managers' notices of the reconciliation and token-refresh jobs."""
    runner = GatewayRunner(gateway or payment_gateway(settings), crypto)
    notice = None if mail is None else FinanceNotice(mail)
    entitlements = Entitlements(SqlEntitlementStore(sessions, settings.db_platform_schema))
    accounts = GatewayAccounts(
        sessions,
        runner,
        entitlements,
        audit,
        OauthStates(secret),
        platform_schema=settings.db_platform_schema,
        redirect_uri=settings.razorpay_oauth_redirect_uri,
        step_up_max_age=step_up_max_age,
        hooks_base_url=settings.hooks_base_url,
        notice=notice,
        clock=clock,
    )
    intents = Intents(
        sessions, runner, entitlements, audit, outbound, Cursors(secret, "payment-intents"), clock=clock
    )
    refunds = Refunds(
        sessions,
        runner,
        entitlements,
        audit,
        Cursors(secret, "refunds"),
        step_up_max_age=step_up_max_age,
        clock=clock,
    )
    poller = IntentPoller(sessions, runner, PaymentProcessor(audit))
    rules = PaymentRules(sessions, entitlements, audit)
    reconciliation = Reconciliation(
        sessions,
        runner,
        entitlements,
        audit,
        Cursors(secret, "reconciliation-runs"),
        Cursors(secret, "reconciliation-items"),
        notice=notice,
        clock=clock,
    )
    return PaymentServices(runner, accounts, intents, refunds, rules, poller, reconciliation)
