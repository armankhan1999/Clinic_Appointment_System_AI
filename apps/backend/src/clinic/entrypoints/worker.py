"""`python -m clinic.entrypoints.worker --queues <list>`: the outbox relay and the queue consumers (backend
LLD 6.8, 8.3, 8.4; P4-S03-T01, P4-S01-T03).

It publishes committed events from the outbox (`clinic.entrypoints.relaying`) and polls the queues named by
`--queues` or WORKER_QUEUES, by default every queue that has a handler, WORKER_CONCURRENCY messages at a time
(`clinic.entrypoints.polling`). It serves no HTTP except its health port (WORKER_HEALTH_PORT, P1-S03-T02),
whose `/readyz` also reports the relay and the last successful poll of each queue. It exits 0 after SIGTERM.

`release_subscriptions` lists the handlers of this release; a feature adds its own. The runs of the recurring
jobs (`clinic.entrypoints.jobs`) have theirs too, the one-off timers theirs (`timers.run`, with the lease of
TIMER_LEASE_SECONDS), and so do clinic notices when TELEGRAM_BOT_TOKEN is set
(`clinic.entrypoints.notices`); without it they wait for a worker that has it. The payments jobs get their
services here too (`clinic.payments.wiring`), with the channels' outbound sender, and so does the
profile-claim job its completion (`clinic.patients.claim_jobs`). The worker refuses to start
for a queue without a handler: configured and silently not consumed, it would look healthy. A worker that
consumes inbox-messaging also runs the inbox pump (P4-S04-T04), which announces stored webhooks.

The only queue adapter is `LocalQueue` (decisions D-69, D-70), whose messages live in this process's memory.
Two consequences until the SQS adapter exists. A worker must consume every queue that has a handler: the relay
marks a row published once its messages are queued, and no other process would ever see them. And what is
queued when the process ends is lost, so this is for development only: LOCAL_OBJECT_DIR, which the worker then
needs, is refused in production. Without it and without a list of queues the worker serves the health port
only, so the container can be deployed and checked.
"""

import argparse
import asyncio
import secrets
import sys
from collections.abc import Callable, Coroutine, Sequence
from datetime import timedelta
from typing import Any, Final

import structlog

from clinic.assistant.app.turns import AGENT_TURNS
from clinic.assistant.wiring import chat_assistant
from clinic.channels.app.inbound import InboundProcessor
from clinic.channels.wiring import channel_services
from clinic.compliance.app.erasure import Erasure
from clinic.compliance.app.erasure_steps import runners as erasure_runners
from clinic.compliance.app.privacy_mail import PrivacyMail
from clinic.compliance.app.rights import RightsDeadline
from clinic.compliance.app.rights_export import RightsExport
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.compliance.infra.consents import SqlConsents
from clinic.compliance.timers import RightsTimer
from clinic.config import DbTarget, WorkerSettings
from clinic.db.session import make_session_factory
from clinic.entrypoints.jobs import release_jobs, timer_work
from clinic.entrypoints.lifecycle import (
    Drain,
    database_readiness,
    dispose_within,
    no_work,
    run_process,
    run_service,
)
from clinic.entrypoints.notices import ClinicNotices, telegram_notices
from clinic.entrypoints.polling import QueuePolls
from clinic.entrypoints.relaying import RelayLoop
from clinic.entrypoints.startup import EXIT_CONFIG, load_settings
from clinic.estimates.app.clock import IrdaiAlerts, IrdaiTimer
from clinic.identity.infra.patient_access import SqlPatientAccess
from clinic.patients.app.claim_window import ClaimCompletion, ClaimNotices
from clinic.patients.claim_jobs import ClaimJobs
from clinic.payments.app.processing import PaymentProcessor
from clinic.payments.app.receipts import Receipts
from clinic.payments.jobs import PaymentJobs
from clinic.payments.wiring import payment_services
from clinic.shared.crypto import build_crypto
from clinic.shared.db import POOLED_ROUTE, DbRouter
from clinic.shared.events import WEBHOOK_RECEIVED
from clinic.shared.jobs import Job, job_subscriptions
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.mail import mail_sender
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.queue_table import QUEUES
from clinic.shared.messaging.relay import OutboxRelay
from clinic.shared.messaging.subscriptions import QueueHandlers, Subscription, subscriptions
from clinic.shared.timers import Timers
from clinic.shared.webhooks.inbox import InboxHandler
from clinic.shared.webhooks.pump import InboxPump

log = structlog.get_logger(__name__)


INBOX_QUEUE: Final = "inbox-messaging"
PAYMENTS_INBOX_QUEUE: Final = "inbox-payments"
# The queues `release_subscriptions` reads, known before any database engine is made.
RELEASE_QUEUES: Final = (
    INBOX_QUEUE,
    PAYMENTS_INBOX_QUEUE,
    "notifications",
    AGENT_TURNS,
    "events",
    "render",
    "exports",
    "erasure",
)


def release_subscriptions(
    settings: WorkerSettings,
    router: DbRouter,
    closers: list[Callable[[], Coroutine[Any, Any, None]]] | None = None,
    payments: PaymentJobs | None = None,
    claims: ClaimJobs | None = None,
    rights: RightsTimer | None = None,
) -> tuple[Subscription, ...]:
    """The handlers of this release, over the databases of `router`. Clients to close at the end go to
    `closers`; `payments`, the payments jobs of this worker, are connected to their services, `claims`, its
    profile-claim job, to the claim completion, and `rights`, its rights-request deadline timer, to the
    mail."""
    crypto = build_crypto(settings, router, settings.db_platform_schema)
    inbound = InboundProcessor(crypto)
    sessions = make_session_factory(router.engine_for(POOLED_ROUTE))
    channels = channel_services(settings, sessions, crypto)
    assistant = chat_assistant(
        settings,
        sessions,
        crypto,
        channels.outbound,
        settings.gemini_api_key,
        settings.db_agent_state_password,
    )
    if closers is not None:
        closers.extend(channels.closers)
        closers.extend(assistant.closers)
    if payments is not None:
        # The jobs make no staff change, so no OAuth state, list cursor or before-and-after hash is made or
        # checked here (random keys), and no step-up counts as fresh.
        payments.connect(
            payment_services(
                settings,
                sessions,
                crypto,
                SqlAuditWriter(secrets.token_bytes(32)),
                channels.outbound,
                secrets.token_bytes(32),
                step_up_max_age=timedelta(0),
                mail=mail_sender(settings),
            )
        )
    if claims is not None:
        # Its audit rows hash before and after states with a random key, as the payments jobs' do.
        audit = SqlAuditWriter(secrets.token_bytes(32))
        claims.connect(ClaimCompletion(SqlConsents(), audit, crypto, ClaimNotices(channels.outbound)))
    if rights is not None:
        # Its audit rows carry no before or after state either.
        rights.connect(
            RightsDeadline(PrivacyMail(mail_sender(settings)), SqlAuditWriter(secrets.token_bytes(32)))
        )
    return subscriptions(
        Subscription(
            "channels.inbox", INBOX_QUEUE, (WEBHOOK_RECEIVED,), InboxHandler(crypto, inbound.processors())
        ),
        # Verified gateway events (E19-S03). Its audit rows carry no before or after state, so the hash key
        # is never used.
        Subscription(
            "payments.inbox",
            PAYMENTS_INBOX_QUEUE,
            (WEBHOOK_RECEIVED,),
            InboxHandler(crypto, {"razorpay": PaymentProcessor(SqlAuditWriter(secrets.token_bytes(32)))}),
        ),
        *channels.deliveries.subscriptions(),
        assistant.turns.subscription(),
        assistant.settings_changed.subscription(),
        # PDF receipts of captured payments (E19-S06); they write no before or after state either.
        Receipts(
            LocalObjectStore.from_settings(settings), SqlAuditWriter(secrets.token_bytes(32))
        ).subscription(),
        # The export file of an approved access request (E02-S04-AC4); no before or after state either.
        RightsExport(
            crypto, LocalObjectStore.from_settings(settings), SqlAuditWriter(secrets.token_bytes(32))
        ).subscription(),
        # Approved erasures, store by store, as clinic_maintenance (E02-S06); no before or after state either.
        Erasure(
            crypto,
            SqlAuditWriter(secrets.token_bytes(32)),
            erasure_runners(settings.db_agent_state_schema, LocalObjectStore.from_settings(settings)),
            access=SqlPatientAccess(),
            state_schema=settings.db_agent_state_schema,
            objects=LocalObjectStore.from_settings(settings),
            replay_log=LocalObjectStore.from_settings(settings),
        ).subscription(),
    )


def _queue_list(value: str) -> list[str]:
    names = value.split(",")
    if not all(name in QUEUES for name in names):
        raise argparse.ArgumentTypeError("expected comma-separated queue names of backend LLD 8.4")
    return names


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m clinic.entrypoints.worker")
    parser.add_argument(
        "--queues", type=_queue_list, help="queues to consume (backend LLD 8.4); replaces WORKER_QUEUES"
    )
    return parser.parse_args(argv)


async def relay_and_consume(
    settings: WorkerSettings,
    queues: Sequence[str],
    handlers: Sequence[Subscription],
    router: DbRouter,
    maintenance: DbRouter | None = None,
    closers: Sequence[Callable[[], Coroutine[Any, Any, None]]] = (),
) -> int:
    """The worker's work, over the databases of `router` and, for the handlers that run as clinic_maintenance,
    of `maintenance`; it closes both, and then calls `closers`. Returns the process exit code.

    It relays to all `handlers` and reads `queues`.
    """
    port = LocalQueue()
    objects = LocalObjectStore.from_settings(settings)
    consumers = [
        QueueHandlers(queue, handlers, port=port, sessions=router, objects=objects, maintenance=maintenance)
        for queue in queues
    ]
    producer = QueueProducer(port=port, objects=objects)
    relay = OutboxRelay(producer=producer, subscriptions=handlers, router=router)
    try:
        async with database_readiness("worker", settings) as database:
            polls = QueuePolls(
                consumers,
                concurrency=settings.worker_concurrency,
                wait_seconds=settings.sqs_wait_time_seconds,
                database=database,
            )
            pump = InboxPump(router) if INBOX_QUEUE in queues else None
            return await serve(polls, RelayLoop(relay), port=settings.worker_health_port, pump=pump)
    finally:
        await dispose_within("worker", router.dispose())
        if maintenance is not None:
            await dispose_within("worker", maintenance.dispose())
        for close in closers:
            await dispose_within("worker", close())


async def serve(polls: QueuePolls, relay: RelayLoop, *, port: int, pump: InboxPump | None = None) -> int:
    """Relay and consume, and pump the webhook inbox, until SIGTERM, with the health port; returns the process
    exit code."""

    async def work(drain: Drain) -> None:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(relay.run(drain))
            tasks.create_task(polls.run(drain))
            if pump is not None:
                tasks.create_task(pump.run(lambda: drain.requested, sleep=drain.pause))

    return await run_service(
        "worker", port=port, probe=polls.ready, work=work, report=lambda: polls.report() | relay.report()
    )


def _refusal(
    settings: WorkerSettings,
    queues: Sequence[str],
    subscribed: Sequence[str],
    handlers: Sequence[Subscription],
) -> tuple[Sequence[str], str] | None:
    """The queues this worker cannot start for, and why. `subscribed` names every queue that has a handler;
    `handlers` are those known before any engine is made, which include every one that runs as maintenance."""
    if missing := [queue for queue in queues if queue not in subscribed]:
        return missing, "no handler is built for these queues; take them out of --queues or WORKER_QUEUES"
    if settings.worker_concurrency < len(queues):
        return queues, "WORKER_CONCURRENCY must be at least the number of queues"
    if settings.local_object_dir is None:
        return queues, "LOCAL_OBJECT_DIR must name the folder that stands in for S3"
    if unread := [queue for queue in subscribed if queue not in queues]:
        return unread, (
            "the local queue lives in this process: a worker must also consume every other queue that has a"
            " handler, or its events are lost"
        )
    if settings.db_maintenance_password is None and (as_maintenance := _maintenance(handlers)):
        return _queues_of(as_maintenance), "DB_MAINTENANCE_PASSWORD is not set, and jobs run as that role"
    return None


def _queues_of(handlers: Sequence[Subscription]) -> list[str]:
    return list(dict.fromkeys(each.queue for each in handlers))


def _maintenance(handlers: Sequence[Subscription]) -> list[Subscription]:
    return [each for each in handlers if each.role == "maintenance"]


def main(
    argv: Sequence[str] | None = None,
    *,
    handlers: Sequence[Subscription] | None = None,
    items: Sequence[Job] | None = None,
) -> int:
    """For tests: `handlers` replaces this release's handlers and the clinic notices, and `items` its jobs
    and timers."""
    args = parse_args(argv)
    settings = load_settings("worker", WorkerSettings)
    defaults = handlers is None
    notices = ClinicNotices() if defaults and settings.telegram_bot_token is not None else None
    timers = None
    payments = None
    claims = None
    rights = None
    if items is None:
        rights = RightsTimer()
        irdai = IrdaiTimer()
        # Its audit rows carry no before or after state, so the hash key is never used.
        irdai.connect(IrdaiAlerts(mail_sender(settings), SqlAuditWriter(secrets.token_bytes(32))))
        timers = Timers(timer_work(rights, irdai), lease=timedelta(seconds=settings.timer_lease_seconds))
        payments = PaymentJobs()
        claims = ClaimJobs()
        items = release_jobs(timers, payments, claims)
    # Every handler but this release's own, which need the database; those run as the app role.
    known = subscriptions(
        *(handlers or ()),
        *((notices.subscription,) if notices is not None else ()),
        *((timers.subscription,) if timers is not None else ()),
        *job_subscriptions(items, settings.db_platform_schema),
    )
    # The queues are known before any engine is made, so a refusal or an idle worker never builds one.
    subscribed = list(dict.fromkeys((*(RELEASE_QUEUES if defaults else ()), *_queues_of(known))))
    queues = list(dict.fromkeys(args.queues or settings.worker_queues))
    has_work = bool(queues) or settings.local_object_dir is not None
    if has_work and not queues:
        queues = subscribed
    log.info(
        "process_started",
        process="worker",
        queues=queues,
        concurrency=settings.worker_concurrency,
        health_port=settings.worker_health_port,
    )
    if not has_work:
        log.warning(
            "process_has_no_work",
            process="worker",
            reason="LOCAL_OBJECT_DIR is not set, so there is no queue; serving the health port only",
        )
        return asyncio.run(
            run_process("worker", settings=settings, port=settings.worker_health_port, work=no_work)
        )
    if refusal := _refusal(settings, queues, subscribed, known):
        refused, reason = refusal
        log.error("worker_refused", process="worker", queues=refused, reason=reason)
        return EXIT_CONFIG
    router = DbRouter.from_settings(settings, DbTarget.app(settings))
    closers: list[Callable[[], Coroutine[Any, Any, None]]] = []
    handlers = (
        subscriptions(*release_subscriptions(settings, router, closers, payments, claims, rights), *known)
        if defaults
        else known
    )
    maintenance = None
    if _maintenance(handlers):
        maintenance = DbRouter.from_settings(settings, DbTarget.worker_maintenance(settings))
    if notices is not None and settings.telegram_bot_token is not None:
        telegram = telegram_notices(settings.telegram_bot_token, router)
        notices.connect(telegram.service)
        closers.append(telegram.close)
    elif defaults:
        log.warning(
            "clinic_notices_not_sent", reason="TELEGRAM_BOT_TOKEN is not set; they wait for a worker with it"
        )
    return asyncio.run(relay_and_consume(settings, queues, handlers, router, maintenance, closers))


if __name__ == "__main__":
    sys.exit(main())
