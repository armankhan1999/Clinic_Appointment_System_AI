"""`python -m clinic.entrypoints.worker --queues <list>`: the outbox relay and the queue consumers (backend
LLD 6.8, 8.3, 8.4; P4-S03-T01, P4-S01-T03).

It publishes committed events from the outbox (`clinic.entrypoints.relaying`) and polls the queues named by
`--queues` or WORKER_QUEUES, WORKER_CONCURRENCY messages at a time (`clinic.entrypoints.polling`). It serves
no HTTP except its health port (WORKER_HEALTH_PORT, P1-S03-T02), whose `/readyz` also reports the relay and
the last successful poll of each queue. It exits 0 after SIGTERM.

SUBSCRIPTIONS lists the handlers of this release, one per queue: a second handler for the events of a queue
needs the consumer to run both for every message (LLD 8.4, `events`), which is not built. It is empty today,
so the worker refuses to start for any queue: one that is configured and silently not consumed would look
healthy. Started without queues it serves the health port only, so the container can be deployed and checked.

The only queue adapter is `LocalQueue` (decisions D-69, D-70), whose messages live in this process's memory.
Two consequences until the SQS adapter exists. A worker must consume every queue that events are routed to:
the relay marks a row published once its queue took it, and no other process would ever see that message. And
what is queued when the process ends is lost, so this is for development only; LOCAL_OBJECT_DIR, which the
worker then needs, is refused in production.
"""

import argparse
import asyncio
import sys
from collections import Counter
from collections.abc import Container, Sequence
from dataclasses import dataclass
from typing import Final

import structlog

from clinic.config import DbTarget, WorkerSettings
from clinic.entrypoints.lifecycle import (
    Drain,
    database_readiness,
    dispose_within,
    no_work,
    run_process,
    run_service,
)
from clinic.entrypoints.polling import QueuePolls
from clinic.entrypoints.relaying import RelayLoop
from clinic.entrypoints.startup import EXIT_CONFIG, load_settings
from clinic.shared.db import DbRouter
from clinic.shared.events import EVENTS
from clinic.shared.local_object_store import LocalObjectStore
from clinic.shared.messaging.consumer import Handler, QueueConsumer
from clinic.shared.messaging.envelope import EventSchemaKey
from clinic.shared.messaging.local_queue import LocalQueue
from clinic.shared.messaging.producer import QueueProducer
from clinic.shared.messaging.queue_table import QUEUES
from clinic.shared.messaging.relay import OutboxRelay

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Subscription:
    """One handler and the queue it reads. `name` is its name in logs, audit rows and
    `consumed_events`, so it never changes (QueueConsumer)."""

    name: str
    queue: str
    handler: Handler
    accepts: Container[EventSchemaKey] = EVENTS


SUBSCRIPTIONS: Final[tuple[Subscription, ...]] = ()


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
    settings: WorkerSettings, subscriptions: Sequence[Subscription], router: DbRouter
) -> int:
    """The worker's work, over the databases of `router`, which it closes; returns the process exit code."""
    port = LocalQueue()
    objects = LocalObjectStore.from_settings(settings)
    consumers = [
        QueueConsumer(
            name=each.name,
            queue=each.queue,
            port=port,
            sessions=router,
            objects=objects,
            handler=each.handler,
            accepts=each.accepts,
        )
        for each in subscriptions
    ]
    relay = OutboxRelay(producer=QueueProducer(port=port, objects=objects), router=router)
    try:
        async with database_readiness("worker", settings) as database:
            polls = QueuePolls(
                consumers,
                concurrency=settings.worker_concurrency,
                wait_seconds=settings.sqs_wait_time_seconds,
                database=database,
            )
            return await serve(polls, RelayLoop(relay), port=settings.worker_health_port)
    finally:
        await dispose_within("worker", router.dispose())


async def serve(polls: QueuePolls, relay: RelayLoop, *, port: int) -> int:
    """Relay and consume until SIGTERM, with the health port; returns the process exit code."""

    async def work(drain: Drain) -> None:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(relay.run(drain))
            tasks.create_task(polls.run(drain))

    return await run_service(
        "worker", port=port, probe=polls.ready, work=work, report=lambda: polls.report() | relay.report()
    )


def _refusal(
    settings: WorkerSettings, queues: Sequence[str], subscriptions: Sequence[Subscription]
) -> tuple[Sequence[str], str] | None:
    """The queues this worker cannot start for, and why."""
    built = Counter(each.queue for each in subscriptions)
    if missing := [queue for queue in queues if queue not in built]:
        return missing, "no consumer is built for these queues; take them out of --queues or WORKER_QUEUES"
    if shared := [queue for queue in queues if built[queue] > 1]:
        return shared, "two handlers of one queue would each get only some of its messages"
    if settings.worker_concurrency < len(queues):
        return queues, "WORKER_CONCURRENCY must be at least the number of queues"
    if settings.local_object_dir is None:
        return queues, "LOCAL_OBJECT_DIR must name the folder that stands in for S3"
    routed = sorted({queue for schema in EVENTS.values() for queue in schema.queues})
    if unread := [queue for queue in routed if queue not in queues]:
        return unread, (
            "the local queue lives in this process: a worker must also consume every queue that events are"
            " routed to, or they are lost"
        )
    return None


def main(argv: Sequence[str] | None = None, *, subscriptions: Sequence[Subscription] = SUBSCRIPTIONS) -> int:
    args = parse_args(argv)
    settings = load_settings("worker", WorkerSettings)
    queues = list(dict.fromkeys(args.queues or settings.worker_queues))
    log.info(
        "process_started",
        process="worker",
        queues=queues,
        concurrency=settings.worker_concurrency,
        health_port=settings.worker_health_port,
    )
    if not queues:
        log.warning(
            "process_has_no_work",
            process="worker",
            reason="no queue is configured, so the outbox relay stays off too; serving the health port only",
        )
        return asyncio.run(
            run_process("worker", settings=settings, port=settings.worker_health_port, work=no_work)
        )
    if refusal := _refusal(settings, queues, subscriptions):
        refused, reason = refusal
        log.error("worker_refused", process="worker", queues=refused, reason=reason)
        return EXIT_CONFIG
    router = DbRouter.from_settings(settings, DbTarget.app(settings))
    chosen = [each for each in subscriptions if each.queue in queues]
    return asyncio.run(relay_and_consume(settings, chosen, router))


if __name__ == "__main__":
    sys.exit(main())
