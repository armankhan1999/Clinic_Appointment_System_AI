"""Keyset batches for backfills whose value differs per row (data LLD 4.1 rule M-9, 4.3; P2-S05-AC3).

A backfill walks its table in primary-key order, BATCH_SIZE keys at a time, and runs one statement per batch.
Each statement commits on its own, so an interrupted run keeps every finished batch, and each statement
carries its own guard (`... IS NULL` for an UPDATE, `NOT EXISTS` for an INSERT), so a re-run passes over the
finished rows without touching them again: no row is written twice and none is skipped. Row locks are taken
one batch at a time and readers never wait for them (MVCC), so the application keeps serving reads.

tenant_id needs none of this: revision 0004's constant default gives every existing row tenant 1's ID with
no row rewrite (data LLD 4.3). The batches are for the consent ledger (0012) and the account-holder split
(0013); values encrypted in Phase 2 are written by an application job through the crypto service instead.

Use inside `op.get_context().autocommit_block()` (rule M-4), or on any synchronous connection in AUTOCOMMIT
mode: in a transaction the batches would commit together, which this module refuses. From revision 0009 on,
the caller runs one backfill per tenant under that tenant's context (rule M-13). Progress is logged as
counts only (rule M-14).

Importable as `batching`, like `fingerprint`.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Final

import structlog
from sqlalchemy import Connection, text

BATCH_SIZE: Final = 5_000
_IDENTIFIER: Final = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

log = structlog.get_logger("migrations.batching")


@dataclass(frozen=True)
class Backfill:
    """One per-row backfill.

    `statement` writes the rows of one batch: it receives the batch's keys as the array parameter `:keys`
    and must skip rows that are already done, for example
    `UPDATE patients SET x = f(y) WHERE id = ANY(:keys) AND x IS NULL`.
    """

    name: str
    table: str
    key: str
    statement: str


@dataclass(frozen=True)
class BackfillResult:
    name: str
    batches: int
    rows_seen: int
    rows_written: int
    elapsed_ms: int


def run_backfill(
    connection: Connection,
    backfill: Backfill,
    *,
    batch_size: int = BATCH_SIZE,
    parameters: dict[str, Any] | None = None,
) -> BackfillResult:
    """Run every batch from the lowest key; the statement's guard makes a re-run skip finished rows."""
    for name in (backfill.table, backfill.key):
        if not _IDENTIFIER.match(name):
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
    while True:
        if after is None:
            batch = connection.execute(first_keys, {"limit": batch_size})
        else:
            batch = connection.execute(next_keys, {"after": after, "limit": batch_size})
        keys = list(batch.scalars())
        if not keys:
            break
        written = connection.execute(write, {**(parameters or {}), "keys": keys}).rowcount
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
    result = BackfillResult(
        backfill.name, batches, rows_seen, rows_written, round((time.monotonic() - started) * 1000)
    )
    log.info(
        "backfill_done",
        backfill=result.name,
        batches=result.batches,
        rows_seen=result.rows_seen,
        rows_written=result.rows_written,
        elapsed_ms=result.elapsed_ms,
    )
    return result
