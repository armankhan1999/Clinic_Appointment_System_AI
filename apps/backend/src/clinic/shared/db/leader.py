"""One leader among several processes: a session-level advisory lock on a connection of its own (backend LLD
8.5; P4-S03-T02).

PostgreSQL releases the lock when the connection ends, however it ends, so a dead leader needs no timeout and
no clean-up. The same makes the connection the proof: while it answers, it holds the lock it took. It must
reach PostgreSQL directly or through a session-mode pooler; behind a transaction-mode pooler each statement
may run on another server connection, and the lock would stay with one of them.

The lock saves work and is not what keeps a job from running twice. A process that lost it a moment ago can
still be writing; the unique key of `job_runs` settles that.
"""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine


class LeaderLock:
    """`engine` is used for this lock only and keeps no pool, so that closing the connection ends it."""

    def __init__(self, engine: AsyncEngine, key: int) -> None:
        self._engine = engine
        self._key = key
        self._connection: AsyncConnection | None = None
        self._held = False

    async def lead(self) -> datetime | None:
        """The database's time if this process is the leader now, None if another one is.

        Raises when the database does not answer. The lock is gone then, and the next call starts again.
        """
        try:
            if self._connection is None:
                self._connection = await self._engine.connect()
                await self._connection.execution_options(isolation_level="AUTOCOMMIT")
            if not self._held:
                self._held = bool(await self._connection.scalar(select(func.pg_try_advisory_lock(self._key))))
            if not self._held:
                return None
            return await self._connection.scalar(select(func.now()))
        except BaseException:
            await self.release()
            raise

    async def release(self) -> None:
        connection, self._connection, self._held = self._connection, None, False
        if connection is not None:
            await connection.close()
