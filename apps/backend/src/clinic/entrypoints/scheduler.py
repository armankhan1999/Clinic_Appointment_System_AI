"""`python -m clinic.entrypoints.scheduler`: starts the recurring jobs (backend LLD 6.8, 8.5; P4-S03-T02).

Any number of schedulers may run; the one that holds the leader lock starts the runs that are due
(`clinic.entrypoints.scheduling`), and the worker does them. The jobs are listed in
`clinic.entrypoints.jobs`. The scheduler serves no HTTP except its health port (SCHEDULER_HEALTH_PORT,
P1-S03-T02), whose `/readyz` also tells whether it leads or stands by. It exits 0 after SIGTERM.

Phase 1's reminder job still runs inside the Telegram bot process (`clinic-bot`) until P4-S03-T03.
"""

import argparse
import asyncio
import os
import socket
import sys
from collections.abc import Sequence

import structlog

from clinic.config import DbTarget, SchedulerSettings
from clinic.db.session import make_engine
from clinic.entrypoints.jobs import JOBS
from clinic.entrypoints.lifecycle import database_readiness, dispose_within, run_service
from clinic.entrypoints.scheduling import SchedulerLoop
from clinic.entrypoints.startup import load_settings
from clinic.shared.clock import SystemClock
from clinic.shared.db import DbRouter
from clinic.shared.db.leader import LeaderLock
from clinic.shared.jobs import Job, JobScheduler

log = structlog.get_logger(__name__)


async def schedule(settings: SchedulerSettings, items: Sequence[Job]) -> int:
    """Start the due runs of `items` until SIGTERM; returns the process exit code."""
    target = DbTarget.app(settings)
    router = DbRouter.from_settings(settings, target)
    direct = make_engine(target, settings.direct(), null_pool=True)
    scheduler = JobScheduler(
        items,
        router=router,
        platform_schema=settings.db_platform_schema,
        owner=f"{socket.gethostname()}:{os.getpid()}"[:200],
    )
    loop = SchedulerLoop(
        LeaderLock(direct, settings.scheduler_lock_key),
        scheduler.tick,
        tick_seconds=settings.scheduler_tick_seconds,
        retry_seconds=settings.scheduler_lock_retry_seconds,
        clock=SystemClock(),
    )
    try:
        async with database_readiness("scheduler", settings) as database:

            async def ready() -> bool:
                return loop.healthy and await database()

            return await run_service(
                "scheduler",
                port=settings.scheduler_health_port,
                probe=ready,
                work=loop.run,
                report=loop.report,
            )
    finally:
        await dispose_within("scheduler", router.dispose())


def main(argv: Sequence[str] | None = None, *, items: Sequence[Job] = JOBS) -> int:
    argparse.ArgumentParser(prog="python -m clinic.entrypoints.scheduler").parse_args(argv)
    settings = load_settings("scheduler", SchedulerSettings)
    log.info(
        "process_started",
        process="scheduler",
        jobs=[each.name for each in items],
        health_port=settings.scheduler_health_port,
    )
    return asyncio.run(schedule(settings, items))


if __name__ == "__main__":
    sys.exit(main())
