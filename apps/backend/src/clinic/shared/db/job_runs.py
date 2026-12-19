"""`platform.job_runs`: one row per job, tenant and window (data LLD 3.2; backend LLD 8.5; revision p007).

Used inside the tenant's unit of work, which also sees the rows of that tenant only.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Text, Uuid, column, func, select, table, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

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

    async def _end(self, session: AsyncSession, run_id: UUID, **values: object) -> None:
        await session.execute(
            update(self._runs).where(self._runs.c.id == run_id).values(finished_at=func.now(), **values)
        )
