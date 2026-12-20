"""`platform.job_runs`: one row per job, tenant and window (data LLD 3.2; backend LLD 8.5; revision p007).

Used inside the tenant's unit of work, which also sees the rows of that tenant only.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, cast
from uuid import UUID

import structlog
from sqlalchemy import (
    BigInteger,
    CursorResult,
    DateTime,
    Text,
    Uuid,
    column,
    delete,
    func,
    select,
    table,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.shared.db.purge import PURGE_LIMIT

log = structlog.get_logger(__name__)

_WINDOW: Final = ("job_name", "tenant_id", "scope_key", "window_start")  # uq_job_runs_window


@dataclass(frozen=True, slots=True)
class JobRun:
    id: UUID
    job_name: str


class JobRuns:
    def __init__(self, platform_schema: str) -> None:
        self._runs = table(
            "job_runs",
            column("id", Uuid()),
            column("job_name", Text()),
            column("tenant_id", Uuid()),
            column("scope_key", Text()),
            column("window_start", DateTime(timezone=True)),
            column("finished_at", DateTime(timezone=True)),
            column("status", Text()),
            column("rows_affected", BigInteger()),
            column("error_code", Text()),
            column("lease_owner", Text()),
            schema=platform_schema,
        )

    async def start(
        self, session: AsyncSession, tenant_id: UUID, windows: Mapping[str, datetime], *, owner: str
    ) -> Sequence[JobRun]:
        """Record a run of each job for its window; returns those that nobody had recorded before."""
        rows = [
            {"job_name": name, "tenant_id": tenant_id, "window_start": window, "lease_owner": owner}
            for name, window in windows.items()
        ]
        runs = self._runs.c
        started = await session.execute(
            insert(self._runs)
            .values(rows)
            .on_conflict_do_nothing(index_elements=_WINDOW)
            .returning(runs.id, runs.job_name)
        )
        return [JobRun(*row) for row in started]

    async def job_name(self, session: AsyncSession, run_id: UUID) -> str | None:
        name: str | None = await session.scalar(
            select(self._runs.c.job_name).where(self._runs.c.id == run_id)
        )
        return name

    async def succeeded(self, session: AsyncSession, run_id: UUID, rows_affected: int) -> None:
        await self._end(session, run_id, status="succeeded", rows_affected=rows_affected, error_code=None)

    async def failed(self, session: AsyncSession, run_id: UUID, error: type[Exception]) -> None:
        """`failed` is not final: the queue tries the run again, and a later try may succeed."""
        await self._end(session, run_id, status="failed", rows_affected=None, error_code=error.__name__[:100])

    async def purge(self, session: AsyncSession, before: datetime) -> int:
        """Delete the ended runs of windows before `before`, up to PURGE_LIMIT, except the newest run of each
        job and scope, which shows when the job last ran however long ago (revision p011). A run still
        `running` stays for a person to look at."""
        runs = self._runs
        newer = runs.alias("newer")
        old = (
            select(runs.c.id)
            .where(
                runs.c.window_start < before,
                runs.c.status != "running",
                # A column, not `*`: the role may read only some of the table's columns.
                select(newer.c.id)
                .where(
                    newer.c.job_name == runs.c.job_name,
                    newer.c.tenant_id == runs.c.tenant_id,
                    newer.c.scope_key == runs.c.scope_key,
                    newer.c.window_start > runs.c.window_start,
                )
                .exists(),
            )
            .limit(PURGE_LIMIT)
        )
        result = cast(CursorResult[Any], await session.execute(delete(runs).where(runs.c.id.in_(old))))
        if result.rowcount == PURGE_LIMIT:
            log.warning("purge_incomplete", table="job_runs", deleted=result.rowcount)
        return result.rowcount

    async def _end(self, session: AsyncSession, run_id: UUID, **values: object) -> None:
        await session.execute(
            update(self._runs).where(self._runs.c.id == run_id).values(finished_at=func.now(), **values)
        )
