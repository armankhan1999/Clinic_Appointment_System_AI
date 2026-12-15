"""Readiness for every process (P1-S03-AC2; backend LLD 6.8): ready only while the database answers in 5 s.

The api and the gateway answer `/readyz` on their own listener; the worker and the scheduler on their health
port (`clinic.entrypoints.lifecycle`). The tenant-free database probe is `clinic.shared.db.readiness`. A probe
failure is "not ready", logged by exception type only: driver errors can quote hosts, roles and SQL.
"""

import asyncio
from collections.abc import Awaitable, Callable

import structlog

log = structlog.get_logger(__name__)

type Readiness = Callable[[], Awaitable[bool]]

# A cold TLS + SCRAM connection to the pooler took 2.7 s (2026-11-03). A load balancer's health-check timeout
# must be longer than this budget, or a 503 that arrives at the budget counts as a timeout.
READINESS_TIMEOUT_S = 5.0


async def is_ready(probe: Readiness) -> bool:
    """Whether `probe` reports ready within the budget."""
    try:
        async with asyncio.timeout(READINESS_TIMEOUT_S):
            ready = await probe()
    except Exception as exc:  # any probe failure means "not ready"; logged, never echoed
        log.warning("readiness_failed", error=type(exc).__name__)
        return False
    return ready
