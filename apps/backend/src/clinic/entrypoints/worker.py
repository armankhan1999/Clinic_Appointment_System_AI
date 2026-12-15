"""`python -m clinic.entrypoints.worker --queues <list>`: the queue consumers' process (backend LLD 6.8, 8.4;
P4-S03-T01).

It polls the queues named by `--queues` or WORKER_QUEUES, WORKER_CONCURRENCY messages at a time
(`clinic.entrypoints.polling`), and serves no HTTP except its health port (WORKER_HEALTH_PORT, P1-S03-T02),
whose `/readyz` also reports the last successful poll of each queue. It exits 0 after SIGTERM.

What it can do today: no consumer has a handler yet, so it refuses to start for any queue, because a queue
named in its configuration and silently not consumed would look healthy. Started without queues it serves the
health port only, so the container can be deployed and checked. The outbox relay comes with P4-S01-T03. The
only queue adapter is `LocalQueue`, whose messages live in one process's memory (decisions D-69, D-70):
nothing another process sends reaches this one until the SQS adapter exists.
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence

import structlog

from clinic.config import WorkerSettings
from clinic.entrypoints.lifecycle import database_readiness, no_work, run_process, run_service
from clinic.entrypoints.polling import QueuePolls
from clinic.entrypoints.startup import EXIT_CONFIG, load_settings
from clinic.shared.messaging.consumer import QueueConsumer
from clinic.shared.messaging.queue_table import QUEUES

log = structlog.get_logger(__name__)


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


async def _consume(settings: WorkerSettings, consumers: Sequence[QueueConsumer]) -> int:
    async with database_readiness("worker", settings) as database:
        polls = QueuePolls(
            consumers,
            concurrency=settings.worker_concurrency,
            wait_seconds=settings.sqs_wait_time_seconds,
            database=database,
        )
        return await serve(polls, port=settings.worker_health_port)


async def serve(polls: QueuePolls, *, port: int) -> int:
    """Consume until SIGTERM, with the health port; returns the process exit code."""
    return await run_service("worker", port=port, probe=polls.ready, work=polls.run, report=polls.report)


def main(argv: Sequence[str] | None = None, *, consumers: Sequence[QueueConsumer] = ()) -> int:
    """`consumers`: one per queue this release can consume. The first handler's task builds them here."""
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
            reason="no queue is configured and no outbox relay is built yet; serving the health port only",
        )
        return asyncio.run(
            run_process("worker", settings=settings, port=settings.worker_health_port, work=no_work)
        )
    built = {consumer.queue: consumer for consumer in consumers}
    if missing := [queue for queue in queues if queue not in built]:
        log.error(
            "worker_refused",
            process="worker",
            queues=missing,
            reason="no consumer is built for these queues; take them out of --queues or WORKER_QUEUES",
        )
        return EXIT_CONFIG
    if settings.worker_concurrency < len(queues):
        log.error(
            "worker_refused",
            process="worker",
            queues=queues,
            reason="WORKER_CONCURRENCY must be at least the number of queues",
        )
        return EXIT_CONFIG
    return asyncio.run(_consume(settings, [built[queue] for queue in queues]))


if __name__ == "__main__":
    sys.exit(main())
