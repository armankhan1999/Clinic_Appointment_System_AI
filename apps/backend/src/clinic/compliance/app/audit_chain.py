"""The per-tenant hash chain over audit_log (E02-S09-T02; E02-S09-AC1, AC2; data LLD 5.7; ADR-225).

Writers only insert into audit_log, as in Phase 1, and take no lock. One sealer per tenant builds the chain:
job `audit.chain` every minute, as the maintenance role in the tenant's unit of work, under
`pg_try_advisory_xact_lock` on the tenant's key, so a second run at the same time does nothing rather than
fork the chain. It takes the tenant's unsealed rows older than SEAL_MARGIN in id order and gives each the next
chain_seq (gapless per tenant; a row that commits late gets the next number) and row_hash =
SHA-256(prev_hash || JCS(row)), prev_hash being the tenant's previous row_hash and 32 zero bytes for the
first. The first run chains the existing rows from the lowest id.

Only the database stamps ts: writers cannot set it (revision 0047), so it is the start of the writer's
transaction, and the unit of work ends every transaction within TRANSACTION_TIMEOUT, shorter than the margin.
A row that is still unsealed is therefore never older than LATE_COMMIT before the newest sealed row, which
bounds the per-minute scan. Job `audit.chain.sweep` checks that daily with the full anti-join, before the
anchor: a row outside that window means a transaction outlived the bound, so it is chained then and alerted.

The canonical row is every audit_log column plus chain_seq: timestamps as UTC with microseconds and a Z,
bigint values as decimal strings, bytea as lower-case hex, inet as Postgres prints it as text, NULL as null
and args_json as its JSON value. The daily anchor, the verification and the export (E02-S09-T03, T04) read
rows through `canonical_row`, so all of them hash the same bytes.
"""

import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

import structlog
from opentelemetry import metrics
from sqlalchemy import BigInteger, ColumnElement, Row, Text, cast, exists, func, insert, select

from clinic.compliance.domain.jcs import JsonValue, NotCanonical, canonical
from clinic.compliance.infra.models import AuditChain
from clinic.db.models import AuditLog
from clinic.shared.db import UnitOfWork
from clinic.shared.db.tenant_context import TRANSACTION_TIMEOUT

log = structlog.get_logger(__name__)

JOB_NAME: Final = "audit.chain"
SWEEP_JOB_NAME: Final = "audit.chain.sweep"
SEAL_MARGIN: Final = timedelta(minutes=2)
# An unsealed row is looked for this far before the newest sealed one: a row can commit after a row with a
# higher id, but not after its transaction's time limit (data LLD 5.7), so this bounds the scan.
LATE_COMMIT: Final = timedelta(minutes=10)
if not TRANSACTION_TIMEOUT < SEAL_MARGIN <= LATE_COMMIT:
    raise RuntimeError("the sealer needs TRANSACTION_TIMEOUT < SEAL_MARGIN <= LATE_COMMIT")
BATCH: Final = 1_000
MAX_BATCHES: Final = 20  # at most 20,000 rows a minute; a longer backlog waits for the next run
GENESIS: Final = bytes(32)

_AUDIT: Final = AuditLog.__table__
_BIGINT: Final = frozenset(column.name for column in _AUDIT.columns if isinstance(column.type, BigInteger))
# inet as text, from the database, so a reader in any language gets the same characters.
AUDIT_COLUMNS: Final = tuple(
    cast(column, Text).label(column.name) if column.name == "ip" else column for column in _AUDIT.columns
)

_meter = metrics.get_meter(__name__)
_sealed = _meter.create_counter(
    "audit_rows_sealed_total", description="audit_log rows added to the tenant's hash chain"
)
_missed = _meter.create_counter(
    "audit_rows_missed_total", description="audit_log rows the per-minute sealer could not reach; an alert"
)


def canonical_row(row: Mapping[Any, Any], chain_seq: int) -> bytes:
    """The JCS bytes that are hashed for one audit_log row, read through `AUDIT_COLUMNS`."""
    document: dict[str, JsonValue] = {"chain_seq": str(chain_seq)}
    for column in _AUDIT.columns:
        document[column.name] = _value(column.name, row[column.name])
    return canonical(document)


def row_hash(prev_hash: bytes, row: Mapping[Any, Any], chain_seq: int) -> bytes:
    return hashlib.sha256(prev_hash + canonical_row(row, chain_seq)).digest()


def _value(name: str, value: object) -> JsonValue:
    if value is None:
        return None
    if name in _BIGINT:
        return str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, bool | int | float | str | list | dict):
        return value  # args_json is a JSON value; canonical() refuses anything JSON cannot carry
    raise NotCanonical(f"audit_log.{name} has no canonical form for {type(value).__name__}")


async def seal(uow: UnitOfWork, now: datetime) -> int:
    """`audit.chain` for the tenant in `uow`: chains the rows written before `now - SEAL_MARGIN`."""
    if not await _locked(uow):
        return 0  # another run is sealing this tenant
    last = await _last(uow)
    window = () if last is None else (_AUDIT.c.ts >= last.ts - LATE_COMMIT,)
    total = await _chain(uow, last, now, window, MAX_BATCHES)
    if total:
        log.info("audit_rows_sealed", rows=total)
    return total


async def sweep(uow: UnitOfWork, now: datetime) -> int:
    """`audit.chain.sweep`: chains the unsealed rows that `seal` no longer reaches, and alerts on them."""
    if not await _locked(uow):
        return 0
    last = await _last(uow)
    if last is None:
        return 0  # the first `seal` chains every row
    total = await _chain(uow, last, now, (_AUDIT.c.ts < last.ts - LATE_COMMIT,), 1)
    if total:
        _missed.add(total)
        log.error("audit_rows_missed_by_sealer", rows=total, more_may_remain=total == BATCH)
    return total


async def _locked(uow: UnitOfWork) -> bool:
    key = f"audit_chain:{uow.context.tenant_id}"
    return bool(
        await uow.session.scalar(select(func.pg_try_advisory_xact_lock(func.hashtextextended(key, 0))))
    )


async def _last(uow: UnitOfWork) -> Row[tuple[int, bytes, datetime]] | None:
    return (
        await uow.session.execute(
            select(AuditChain.chain_seq, AuditChain.row_hash, _AUDIT.c.ts)
            .join(_AUDIT, _AUDIT.c.id == AuditChain.audit_log_id)
            .order_by(AuditChain.chain_seq.desc())
            .limit(1)
        )
    ).first()


async def _chain(
    uow: UnitOfWork,
    last: Row[tuple[int, bytes, datetime]] | None,
    now: datetime,
    window: tuple[ColumnElement[bool], ...],
    batches: int,
) -> int:
    """Chains after `last`, in id order, the unsealed rows older than the margin within `window`."""
    seq, prev = (last.chain_seq, last.row_hash) if last is not None else (0, GENESIS)
    unsealed = (
        select(*AUDIT_COLUMNS)
        .where(
            _AUDIT.c.ts < now - SEAL_MARGIN,
            ~exists().where(AuditChain.audit_log_id == _AUDIT.c.id),
            *window,
        )
        .order_by(_AUDIT.c.id)
        .limit(BATCH)
    )
    total = 0
    for _ in range(batches):
        rows = (await uow.session.execute(unsealed)).mappings().all()
        if not rows:
            break
        entries = []
        for row in rows:
            seq += 1
            sealed = row_hash(prev, row, seq)
            entries.append(
                {"chain_seq": seq, "audit_log_id": row["id"], "prev_hash": prev, "row_hash": sealed}
            )
            prev = sealed
        await uow.session.execute(insert(AuditChain), entries)
        total += len(rows)
        if len(rows) < BATCH:
            break
    if total:
        _sealed.add(total)
    return total
