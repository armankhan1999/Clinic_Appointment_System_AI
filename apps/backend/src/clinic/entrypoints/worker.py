"""`python -m clinic.entrypoints.worker --queues <list>`: outbox relay and queue consumers (LLD 6.8, 8.4).

Neither the outbox relay (P4-S02) nor any queue consumer (P4-S03-T01 and later) is built yet. The worker
validates its arguments and settings, says plainly at start that it has no work, and serves only its health
port (WORKER_HEALTH_PORT, P1-S03-T02) until SIGTERM, so the container can be deployed and health-checked; it
exits 0 after SIGTERM. It never serves HTTP except its health port.
"""

import argparse
import asyncio
import re
import sys
from collections.abc import Sequence

import structlog

from clinic.config import WorkerSettings
from clinic.entrypoints.lifecycle import no_work, run_process
from clinic.entrypoints.startup import load_settings

log = structlog.get_logger(__name__)

_QUEUE_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def _queue_list(value: str) -> list[str]:
    names = value.split(",")
    if not all(_QUEUE_NAME.fullmatch(name) for name in names):
        raise argparse.ArgumentTypeError("expected comma-separated queue names such as inbox-messaging")
    return names


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m clinic.entrypoints.worker")
    parser.add_argument("--queues", type=_queue_list, default=[], help="queues to consume (backend LLD 8.4)")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    settings = load_settings("worker", WorkerSettings)
    log.info("process_started", process="worker", queues=args.queues, health_port=settings.worker_health_port)
    log.warning(
        "process_has_no_work",
        process="worker",
        reason="no outbox relay or queue consumer is built yet; serving the health port only",
    )
    return asyncio.run(
        run_process("worker", settings=settings, port=settings.worker_health_port, work=no_work)
    )


if __name__ == "__main__":
    sys.exit(main())
