"""`python -m clinic.entrypoints.scheduler`: leader-elected schedules (backend LLD 6.8, 8.5).

The leader lock (a Postgres advisory lock on a direct connection) and the job schedule come with P4-S03-T02.
Until then the scheduler validates its settings, says plainly at start that nothing is built for it, and
serves only its health port (SCHEDULER_HEALTH_PORT, P1-S03-T02) until SIGTERM; it exits 0 after SIGTERM. Phase
1's reminder and notification jobs still run inside the Telegram bot process (`clinic-bot`).
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence

import structlog

from clinic.config import SchedulerSettings
from clinic.entrypoints.lifecycle import no_work, run_process
from clinic.entrypoints.startup import load_settings

log = structlog.get_logger(__name__)


def main(argv: Sequence[str] | None = None) -> int:
    argparse.ArgumentParser(prog="python -m clinic.entrypoints.scheduler").parse_args(argv)
    settings = load_settings("scheduler", SchedulerSettings)
    log.info("process_started", process="scheduler", health_port=settings.scheduler_health_port)
    log.warning(
        "process_has_no_work",
        process="scheduler",
        reason="no leader lock or job schedule is built yet; serving the health port only",
    )
    return asyncio.run(
        run_process("scheduler", settings=settings, port=settings.scheduler_health_port, work=no_work)
    )


if __name__ == "__main__":
    sys.exit(main())
