"""`backfill_account_holders`: the encrypted half of revision 0013's backfill (E06-S01-T03; data LLD 4.4, 5.5,
5.6).

Revision 0013 made a holder and a `self` link for every Telegram patient by SQL, without a number, because SQL
never sees a key. This job, which the pre-deploy migration job runs right after the revisions, completes them:
for every live patient with a Phase 1 number it seals the number onto the patient row and onto the holder
whose id is the patient's, and makes that holder and its `self` link for a patient with neither (a walk-in).

Batches of 5,000 patients by id, one transaction per batch under the tenant's context, so a stop loses at most
a batch and a re-run does only what is left: each write is guarded by the value it read. A number that already
belongs to another holder of the record group (one who signed in on the web first) is left on the patient row;
the desk binds that person to the family (E06-S09). Logs carry counts only, never a number or a row id.
"""

import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, cast

import structlog
from sqlalchemy import (
    Column,
    CursorResult,
    LargeBinary,
    SmallInteger,
    Table,
    Text,
    Uuid,
    and_,
    column,
    exists,
    or_,
    select,
    update,
    values,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import Patient
from clinic.domain.patients import InvalidPhoneError, normalise_phone
from clinic.identity.domain.patient_otp import last4
from clinic.patients.app.family import HOLDER_PHONE, PERSON_PHONE
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.db import is_database_unreachable
from clinic.shared.db.unit_of_work import SessionSource, UnitOfWork
from clinic.shared.observability import new_request_id, safe_exception_fields
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

log = structlog.get_logger(__name__)

JOB_NAME: Final = "backfill_account_holders"
BATCH_SIZE: Final = 5_000
_ACTOR: Final = Actor(kind="system", audit_id="migrate")
_PATIENTS: Final = cast(Table, Patient.__table__)
_HOLDERS: Final = cast(Table, AccountHolder.__table__)
# Seven parameters a row: 500 rows a statement stay far below asyncpg's limit of 32,767.
_CHUNK: Final = 500

# id, the Phase 1 value read, ciphertext, blind index, last four digits, key versions.
type _Seal = tuple[uuid.UUID, str | None, bytes, bytes, str, int, int]


@dataclass(slots=True)
class BackfillCounts:
    """What one run did, for the migration job's report (E06-S01-AC1)."""

    tenants: int = 0
    patients_sealed: int = 0
    holders_completed: int = 0
    holders_created: int = 0
    # The number already belongs to another holder of the record group: left for the desk to bind.
    numbers_taken: int = 0
    # A Phase 1 value that is not a valid E.164 number: Phase 1 validated it, so this is rare and counted.
    unreadable: int = 0
    failed_tenants: list[str] = field(default_factory=list)

    def merge(self, other: BackfillCounts) -> None:
        self.patients_sealed += other.patients_sealed
        self.holders_completed += other.holders_completed
        self.holders_created += other.holders_created
        self.numbers_taken += other.numbers_taken
        self.unreadable += other.unreadable


@dataclass(frozen=True, slots=True)
class _Row:
    id: uuid.UUID
    phone: str
    record_group: str
    patient_sealed: bool
    holder_exists: bool
    holder_sealed: bool
    linked: bool


async def _pending(session: AsyncSession, after: uuid.UUID | None, limit: int) -> list[_Row]:
    linked = exists().where(FamilyLink.patient_id == Patient.id, FamilyLink.status == "active")
    query = (
        select(
            Patient.id,
            Patient.phone,
            Patient.record_group,
            Patient.phone_ct.is_not(None).label("patient_sealed"),
            AccountHolder.id.is_not(None).label("holder_exists"),
            AccountHolder.phone_ct.is_not(None).label("holder_sealed"),
            linked.label("linked"),
        )
        .outerjoin(AccountHolder, AccountHolder.id == Patient.id)
        .where(
            Patient.deleted_at.is_(None),
            Patient.phone.is_not(None),
            or_(
                Patient.phone_ct.is_(None),
                and_(AccountHolder.id.is_not(None), AccountHolder.phone_ct.is_(None)),
                and_(AccountHolder.id.is_(None), ~linked),
            ),
        )
        .order_by(Patient.id)
        .limit(limit)
    )
    if after is not None:
        query = query.where(Patient.id > after)
    rows = (await session.execute(query)).all()
    return [
        _Row(r.id, r.phone, r.record_group, r.patient_sealed, r.holder_exists, r.holder_sealed, r.linked)
        for r in rows
    ]


async def backfill_account_holders(
    sessions: SessionSource, crypto: Crypto, tenant_ids: Sequence[uuid.UUID], *, batch_size: int = BATCH_SIZE
) -> BackfillCounts:
    """Runs the job for every tenant of `tenant_ids`. A tenant that fails is reported and the others go on;
    an unreachable database stops the run."""
    total = BackfillCounts()
    for tenant_id in tenant_ids:
        ctx = TenantContext(tenant_id=tenant_id, actor=_ACTOR, source="job", request_id=new_request_id())
        with (
            tenant_scope(ctx),
            structlog.contextvars.bound_contextvars(job=JOB_NAME, tenant_id=str(tenant_id)),
        ):
            try:
                done = await _tenant(sessions, crypto, ctx, batch_size)
            except Exception as exc:
                if is_database_unreachable(exc):
                    raise
                total.failed_tenants.append(str(tenant_id))
                log.error("backfill_tenant_failed", **safe_exception_fields(exc))
                continue
        total.tenants += 1
        total.merge(done)
    log.info(
        "backfill_done",
        job=JOB_NAME,
        tenants=total.tenants,
        failed_tenants=len(total.failed_tenants),
        patients_sealed=total.patients_sealed,
        holders_completed=total.holders_completed,
        holders_created=total.holders_created,
        numbers_taken=total.numbers_taken,
        unreadable=total.unreadable,
    )
    return total


async def _tenant(
    sessions: SessionSource, crypto: Crypto, ctx: TenantContext, batch_size: int
) -> BackfillCounts:
    counts = BackfillCounts()
    keys: TenantKeys | None = None
    after: uuid.UUID | None = None
    while True:
        async with UnitOfWork(sessions, ctx) as uow:
            rows = await _pending(uow.session, after, batch_size)
            if rows:
                keys = keys or await crypto.keys(ctx)  # loaded only when there is work
                counts.merge(await _batch(uow.session, keys, rows))
        if len(rows) < batch_size:
            return counts
        after = rows[-1].id


async def _batch(session: AsyncSession, keys: TenantKeys, rows: Sequence[_Row]) -> BackfillCounts:
    counts = BackfillCounts()
    numbers: dict[uuid.UUID, str] = {}
    for row in rows:
        try:
            numbers[row.id] = normalise_phone(row.phone)
        except InvalidPhoneError:
            counts.unreadable += 1
    seals: list[_Seal] = []
    for row in rows:
        e164 = numbers.get(row.id)
        if e164 is None or row.patient_sealed:
            continue
        sealed, index = keys.seal(PERSON_PHONE, row.id, e164), keys.blind_index("phone", e164)
        seals.append(
            (
                row.id,
                row.phone,
                sealed.ciphertext,
                index.value,
                last4(e164),
                sealed.key_version,
                index.key_version,
            )
        )
    for chunk in _chunks(seals):
        counts.patients_sealed += await _seal(session, _PATIENTS, chunk, guard=_PATIENTS.c.phone)
    holders = [
        r for r in rows if r.id in numbers and (not r.holder_sealed if r.holder_exists else not r.linked)
    ]
    if holders:
        await _holders(session, keys, holders, numbers, counts)
    return counts


async def _holders(
    session: AsyncSession,
    keys: TenantKeys,
    rows: Sequence[_Row],
    numbers: dict[uuid.UUID, str],
    counts: BackfillCounts,
) -> None:
    candidates = {r.id: keys.blind_index_candidates("phone", numbers[r.id]) for r in rows}
    held = {
        (group, bytes(index or b""))
        for group, index in (
            await session.execute(
                select(AccountHolder.record_group, AccountHolder.phone_bidx).where(
                    AccountHolder.phone_bidx.in_([c for each in candidates.values() for c in each])
                )
            )
        ).all()
    }
    completed: list[_Seal] = []
    created: list[dict[str, Any]] = []
    for row in rows:
        if any((row.record_group, c) in held for c in candidates[row.id]):
            counts.numbers_taken += 1
            continue
        e164 = numbers[row.id]
        sealed, index = keys.seal(HOLDER_PHONE, row.id, e164), keys.blind_index("phone", e164)
        held.add((row.record_group, index.value))  # a second row of the batch with the number is taken
        if row.holder_exists:
            completed.append(
                (
                    row.id,
                    None,
                    sealed.ciphertext,
                    index.value,
                    last4(e164),
                    sealed.key_version,
                    index.key_version,
                )
            )
        else:
            created.append(
                {"id": row.id, "phone_ct": sealed.ciphertext, "phone_bidx": index.value,
                 "phone_last4": last4(e164), "enc_key_version": sealed.key_version,
                 "bidx_key_version": index.key_version, "record_group": row.record_group}
            )  # fmt: skip
    for chunk in _chunks(completed):
        counts.holders_completed += await _seal(session, _HOLDERS, chunk)
    for part in _chunks(created):
        made = (
            await session.scalars(
                insert(AccountHolder).values(part).on_conflict_do_nothing().returning(AccountHolder.id)
            )
        ).all()
        counts.holders_created += len(made)
        counts.numbers_taken += len(part) - len(made)
        if made:
            await session.execute(
                insert(FamilyLink)
                .values(
                    [{"id": i, "account_holder_id": i, "patient_id": i, "relationship": "self"} for i in made]
                )
                .on_conflict_do_nothing()
            )


async def _seal(
    session: AsyncSession, table: Table, rows: Sequence[_Seal], *, guard: Column[Any] | None = None
) -> int:
    """One UPDATE ... FROM (VALUES ...) for `rows`, each written only while the row has no sealed number yet
    and, with `guard`, still holds the value that was sealed."""
    given = values(
        column("row_id", Uuid()), column("read", Text()), column("ct", LargeBinary()),
        column("bidx", LargeBinary()), column("l4", Text()), column("ev", SmallInteger()),
        column("bv", SmallInteger()), name="sealed",
    ).data(list(rows))  # fmt: skip
    conditions = [table.c.id == given.c.row_id, table.c.phone_ct.is_(None)]
    if guard is not None:
        conditions.append(guard == given.c.read)
    written = cast(
        CursorResult[Any],
        await session.execute(
            update(table)
            .where(*conditions)
            .values(
                phone_ct=given.c.ct,
                phone_bidx=given.c.bidx,
                phone_last4=given.c.l4,
                enc_key_version=given.c.ev,
                bidx_key_version=given.c.bv,
            )
        ),
    )
    return written.rowcount


def _chunks[T](items: Sequence[T]) -> Iterator[Sequence[T]]:
    for start in range(0, len(items), _CHUNK):
        yield items[start : start + _CHUNK]
