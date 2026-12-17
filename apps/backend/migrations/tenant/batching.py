"""Keyset batches for backfills whose value differs per row (data LLD 4.1 rule M-9, 4.3; P2-S05-AC3).

A backfill walks its table in primary-key order, BATCH_SIZE keys at a time. Each batch is one short
transaction: it sets the tenant's context first (`set_config('app.tenant_id', :t, true)`, rule M-13), reads
the batch's keys and runs one statement, then commits, so an interrupted run keeps every finished batch.
Each statement carries its own guard (`... IS NULL` for an UPDATE; for an INSERT, `ON CONFLICT DO NOTHING`
against a unique key, because a `NOT EXISTS` guard does not stop a concurrent writer), so a re-run passes over
the finished rows without writing them again. A row inserted below the cursor while the run is under way is
not in any batch: the run ends by counting the rows its guard still matches and fails unless none is left,
and a re-run, which starts again from the lowest key, picks them up. Row locks are taken one batch at a time
and readers never wait for them (MVCC), so the application keeps serving reads.

tenant_id needs none of this: revision 0004's constant default gives every existing row tenant 1's ID with
no row rewrite (data LLD 4.3). The batches are for the consent ledger (0012) and the account-holder split
(0013); values encrypted in Phase 2 are written by an application job through the crypto service instead.

Use inside `op.get_context().autocommit_block()` (rule M-4), or on any synchronous connection in AUTOCOMMIT
mode: the batches open and commit their own transactions, which a surrounding transaction would swallow, so
this module refuses one. From revision 0009 on the tables are forced, so the caller passes the tenant and
runs one backfill per tenant (rule M-13). Progress is logged as counts only, and a failed batch as its
SQLSTATE and constraint name only (rule M-14): the driver's message would carry the failing row in its
DETAIL. Callers count the rows a constraint would reject before they write, so a constraint is never the
detector.

Importable as `batching`, like `fingerprint`.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

import structlog
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError

BATCH_SIZE: Final = 5_000
_IDENTIFIER: Final = re.compile(r"[a-z_][a-z0-9_]{0,62}")

log = structlog.get_logger("migrations.batching")


class BackfillError(RuntimeError):
    """A batch failed; the batches before it are committed. The message holds no row value."""


class BackfillIncompleteError(BackfillError):
    """The batches ran, but rows the guard still matches are left."""


@dataclass(frozen=True)
class Backfill:
    """One per-row backfill.

    `statement` writes the rows of one batch: it receives the batch's keys as the array parameter `:keys`
    and must skip rows that are already done, for example
    `UPDATE patients SET x = f(y) WHERE id = ANY(:keys) AND x IS NULL`. `remaining` counts the rows the same
    guard still matches, for example `SELECT count(*) FROM patients WHERE x IS NULL`.
    """

    name: str
    table: str
    key: str
    statement: str
    remaining: str


@dataclass(frozen=True)
class BackfillResult:
    name: str
    batches: int
    rows_seen: int
    rows_written: int
    elapsed_ms: int


def _driver_fields(exc: DBAPIError) -> tuple[str | None, str | None]:
    """SQLSTATE and constraint name, never the message: it or its DETAIL can hold a row's values."""
    driver_error = exc.orig.__cause__ if exc.orig is not None else None
    sqlstate = getattr(exc.orig, "sqlstate", None)
    constraint = getattr(driver_error, "constraint_name", None)
    return (
        sqlstate if isinstance(sqlstate, str) else None,
        constraint if isinstance(constraint, str) else None,
    )


def _failure(name: str, step: str, exc: DBAPIError) -> BackfillError:
    sqlstate, constraint = _driver_fields(exc)
    log.error("backfill_failed", backfill=name, step=step, sqlstate=sqlstate, constraint=constraint)
    return BackfillError(
        f"backfill {name} stopped in {step} (SQLSTATE {sqlstate}, constraint {constraint}); the batches "
        "before it are committed and a re-run resumes from the lowest key"
    )


def _transaction[T](connection: Connection, tenant_id: str | None, work: Callable[[], T]) -> T:
    """One transaction on an AUTOCOMMIT connection, opened with the tenant's context when one is given."""
    connection.execute(text("BEGIN"))
    try:
        if tenant_id is not None:
            connection.execute(
                text("SELECT set_config('app.tenant_id', :tenant_id, true)"), {"tenant_id": tenant_id}
            )
        result = work()
    except BaseException:
        try:
            connection.execute(text("ROLLBACK"))
        except DBAPIError:
            # The connection is gone; the server rolls the transaction back when it notices.
            log.warning("backfill_rollback_failed")
        raise
    connection.execute(text("COMMIT"))
    return result


def run_backfill(
    connection: Connection,
    backfill: Backfill,
    *,
    tenant_id: str | None = None,
    batch_size: int = BATCH_SIZE,
    parameters: dict[str, Any] | None = None,
) -> BackfillResult:
    """Run every batch from the lowest key, then require that the guard matches no row any more."""
    for name in (backfill.table, backfill.key):
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"unsafe identifier {name!r}")
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    if connection.get_execution_options().get("isolation_level") != "AUTOCOMMIT":
        raise RuntimeError("run_backfill needs an AUTOCOMMIT connection: one commit per batch (rule M-9)")
    # Identifiers passed the check above; the cursor and batch size are bound parameters.
    order = f"ORDER BY {backfill.key} LIMIT :limit"
    first_keys = text(f"SELECT {backfill.key} FROM {backfill.table} {order}")  # noqa: S608
    next_keys = text(f"SELECT {backfill.key} FROM {backfill.table} WHERE {backfill.key} > :after {order}")  # noqa: S608
    write = text(backfill.statement)
    started = time.monotonic()
    after: Any = None
    batches = rows_seen = rows_written = 0

    def one_batch() -> tuple[list[Any], int]:
        if after is None:
            batch = connection.execute(first_keys, {"limit": batch_size})
        else:
            batch = connection.execute(next_keys, {"after": after, "limit": batch_size})
        keys = list(batch.scalars())
        if not keys:
            return keys, 0
        return keys, connection.execute(write, {**(parameters or {}), "keys": keys}).rowcount

    def remaining() -> int:
        return int(connection.execute(text(backfill.remaining), parameters or {}).scalar_one())

    while True:
        try:
            keys, written = _transaction(connection, tenant_id, one_batch)
        except DBAPIError as exc:
            raise _failure(backfill.name, f"batch {batches + 1}", exc) from None
        if not keys:
            break
        batches += 1
        rows_seen += len(keys)
        rows_written += max(written, 0)
        after = keys[-1]
        log.info(
            "backfill_batch",
            backfill=backfill.name,
            batch=batches,
            rows_in_batch=len(keys),
            rows_written=written,
            rows_seen=rows_seen,
        )
    try:
        left = _transaction(connection, tenant_id, remaining)
    except DBAPIError as exc:
        raise _failure(backfill.name, "closing count", exc) from None
    result = BackfillResult(
        backfill.name, batches, rows_seen, rows_written, round((time.monotonic() - started) * 1000)
    )
    log.info(
        "backfill_done",
        backfill=result.name,
        batches=result.batches,
        rows_seen=result.rows_seen,
        rows_written=result.rows_written,
        rows_left=left,
        elapsed_ms=result.elapsed_ms,
    )
    if left:
        raise BackfillIncompleteError(
            f"backfill {backfill.name}: {left} rows still match its guard after the last batch; run it again"
        )
    return result
