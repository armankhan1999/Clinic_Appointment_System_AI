"""Deletes old rows of one tenant, a bounded number per statement (data LLD 5.1)."""

from typing import Any, Final, cast

import structlog
from sqlalchemy import ColumnElement, CursorResult, delete, inspect, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Base

log = structlog.get_logger(__name__)

PURGE_LIMIT: Final = 50_000  # well inside the 60 s statement_timeout of clinic_maintenance


async def delete_old(session: AsyncSession, model: type[Base], *conditions: ColumnElement[bool]) -> int:
    """Delete up to PURGE_LIMIT rows that meet `conditions`; the rest wait for the next run."""
    key = tuple_(*inspect(model).primary_key)
    old = select(*key.clauses).where(*conditions).limit(PURGE_LIMIT)
    result = cast(CursorResult[Any], await session.execute(delete(model).where(key.in_(old))))
    if result.rowcount == PURGE_LIMIT:
        log.warning("purge_incomplete", table=model.__tablename__, deleted=result.rowcount)
    return result.rowcount
