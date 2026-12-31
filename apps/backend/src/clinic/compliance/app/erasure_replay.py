"""Erasure replay: a restored database never brings an erased person back (E02-S06-T04; AC4; data LLD 5.4).

A backup taken before an erasure still holds the person. Before a restored database serves traffic, the
restore runbook runs `python -m clinic.entrypoints.erasure_replay`, which calls `replay` once per tenant as
clinic_maintenance. `replay` reads the tenant's entries in the replay log (`certificates.REPLAY`), hashes
every patient and account holder id under each live blind-index key, and for every entry that matches runs
the stores kept in the database again, with a fresh inventory and the same runners as the job, ending with
`db_rows` and its verification. Stores outside the database were not restored; a recording or file a restored
row still names is erased again, which does nothing when it is already gone.

An erased person keeps a pseudonymised row, so every entry matches and is replayed; the runners change
nothing more for a person already erased. Each entry runs in a savepoint: one that fails (a hold now covers
the person, a store does not answer) is reported by job id and error code, and the others go on.

An entry that matches nobody is `absent` (the copy is older than the person) only when the copy holds the
blind-index key version the entry was hashed with. Without that key nothing could match, so the entry fails
(`hash_key_missing`), as does a version 1 entry, which does not name its key (`hash_key_unknown`), and an
entry that cannot be read (`entry_unreadable`): the restore stops instead of serving a copy that may still
hold the person.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from clinic.compliance.app.certificates import HASH_DOMAIN, REPLAY
from clinic.compliance.app.erasure_db import Subject
from clinic.compliance.app.erasure_inventory import take
from clinic.compliance.app.erasure_steps import StepFailedError, StepRun, StepRunner
from clinic.compliance.infra.models import ErasureJob
from clinic.db.models import Patient
from clinic.patients.infra.models import AccountHolder
from clinic.shared.crypto import Crypto, TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.object_store import ListableObjectStore, ObjectTooLargeError

log = structlog.get_logger(__name__)

# The stores kept in this database, in the job's order; traces, caches and the HIS notice are elsewhere.
REPLAYED: Final = (
    "checkpoints",
    "eval_cases",
    "vectors",
    "recordings",
    "transcripts",
    "s3_objects",
    "db_rows",
)
ENTRY_MAX_BYTES: Final = 4096
BATCH: Final = 1000


@dataclass(frozen=True, slots=True)
class ReplayEntry:
    erasure_job_id: UUID
    approved_by: UUID
    hashes: Mapping[str, str]
    key_version: int | None  # None in a version 1 entry

    @classmethod
    def parse(cls, data: bytes) -> ReplayEntry:
        doc: dict[str, Any] = json.loads(data)
        schema = doc.get("schema_version")
        if schema not in {1, 2} or doc.get("kind") != "subject":
            raise ValueError("not a subject entry of the replay log's version 1 or 2")
        hashes = {name: str(value) for name, value in dict(doc["subject_hash"]).items()}
        version = doc["hash_key_version"] if schema == 2 else None
        if version is not None and (type(version) is not int or version < 1):
            raise ValueError("hash_key_version is not a key version")
        return cls(UUID(doc["erasure_job_id"]), UUID(doc["approved_by"]), hashes, version)


@dataclass
class Replayed:
    entries: int = 0
    matched: int = 0
    absent: int = 0  # matched nobody under the key that hashed them: the person was never in this copy
    rows: int = 0
    failed: dict[str, str] = field(default_factory=dict)  # erasure job id: error code


async def replay(
    uow: UnitOfWork,
    crypto: Crypto,
    replay_log: ListableObjectStore,
    runners: Mapping[str, StepRunner],
    *,
    state_schema: str,
    now: datetime,
) -> Replayed:
    """The tenant of `uow`, in its transaction."""
    session, tenant_id = uow.session, uow.context.tenant_id
    listed = await replay_log.listed(tenant_id, REPLAY)
    done = Replayed(entries=len(listed))
    entries: list[ReplayEntry] = []
    for key in listed:
        try:
            entries.append(ReplayEntry.parse(await replay_log.get(key, max_bytes=ENTRY_MAX_BYTES)))
        except ValueError, KeyError, TypeError, ObjectTooLargeError:
            done.failed[str(key.object_id)] = "entry_unreadable"
    if not entries:
        return done
    keys = await crypto.keys(uow.context)
    wanted = {value for entry in entries for value in entry.hashes.values()}
    patients = await _matches(session, keys, Patient.id, wanted)
    holders = await _matches(session, keys, AccountHolder.id, wanted)
    for entry in entries:
        patient_id = patients.get(entry.hashes.get("subject", ""))
        holder_id = holders.get(entry.hashes.get("account", ""))
        if patient_id is None and holder_id is None:
            if entry.key_version is None:
                done.failed[str(entry.erasure_job_id)] = "hash_key_unknown"
            elif entry.key_version not in keys.blind_index_versions:
                done.failed[str(entry.erasure_job_id)] = "hash_key_missing"
            else:
                done.absent += 1
            continue
        subject = Subject(patient_id, holder_id)
        done.matched += 1
        job = await session.get(ErasureJob, entry.erasure_job_id) or ErasureJob(
            id=entry.erasure_job_id, approved_by=entry.approved_by
        )  # a copy taken before the approval has no job row; the runners need only its id and approver
        try:
            async with session.begin_nested():
                done.rows += await _run(session, job, subject, keys, runners, tenant_id, state_schema, now)
        except StepFailedError as failed:
            done.failed[str(entry.erasure_job_id)] = failed.code
        except Exception as error:  # any store's failure: reported for this entry, the others go on
            done.failed[str(entry.erasure_job_id)] = type(error).__name__
    log.info(
        "erasure_replayed",
        entries=done.entries,
        matched=done.matched,
        absent=done.absent,
        rows=done.rows,
        failed=len(done.failed),
    )
    return done


async def _run(
    session: AsyncSession,
    job: ErasureJob,
    subject: Subject,
    keys: TenantKeys,
    runners: Mapping[str, StepRunner],
    tenant_id: UUID,
    state_schema: str,
    now: datetime,
) -> int:
    inventory = await take(session, subject, tenant_id, state_schema)
    rows = 0
    for name in REPLAYED:
        result = await runners[name](StepRun(session, job, subject, dict(inventory.get(name, {})), now, keys))
        rows += result.items
    return rows


async def _matches(
    session: AsyncSession, keys: TenantKeys, column: InstrumentedAttribute[UUID], wanted: set[str]
) -> dict[str, UUID]:
    """Each wanted hash that one of the column's ids gives under a live blind-index key, with that id."""
    found: dict[str, UUID] = {}
    ids = await session.stream_scalars(select(column).execution_options(yield_per=BATCH))
    async for each in ids:
        for candidate in keys.blind_index_candidates(HASH_DOMAIN, str(each)):
            if candidate.hex() in wanted:
                found[candidate.hex()] = each
    return found
