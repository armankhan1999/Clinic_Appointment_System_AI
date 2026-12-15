"""`python -m clinic.entrypoints.scheduler`: leader-elected schedules (backend LLD 6.8, 8.5).

The leader lock (a Postgres advisory lock on a direct connection) and the job schedule come with P4-S03-T02,
so the scheduler validates its settings, says nothing is built for it yet, and exits with EX_UNAVAILABLE.
Phase 1's reminder and notification jobs still run inside the Telegram bot process (`clinic-bot`).
"""

import argparse
import sys
from collections.abc import Sequence

import structlog

from clinic.config import ProcessSettings
from clinic.entrypoints.startup import EXIT_UNAVAILABLE, load_settings

log = structlog.get_logger(__name__)


def main(argv: Sequence[str] | None = None) -> int:
    argparse.ArgumentParser(prog="python -m clinic.entrypoints.scheduler").parse_args(argv)
    load_settings("scheduler", ProcessSettings)
    log.info("process_started", process="scheduler")
    log.error(
        "process_has_no_work", process="scheduler", reason="no leader lock or job schedule is built yet"
    )
    return EXIT_UNAVAILABLE


if __name__ == "__main__":
    sys.exit(main())
