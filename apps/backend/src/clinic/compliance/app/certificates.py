"""The erasure certificate and the backup replay entry (E02-S06-T04; E02-S06-AC3-AC5; data LLD 5.3, 5.4).

`issue` runs in the transaction that finds every step final (`erasure.certificate_ready`):
- the certificate, a PDF stored under `<tenant>/erasure-certificates/<job id>` and indexed as a `documents`
  row of kind `erasure_certificate` with no patient. It lists each store with its result, the time it
  finished and what it checked; what was kept, and why; and the stores the job does not edit, including
  backups, which age out within 35 days. It holds no erased value: the person appears only as the subject's
  hash. Its SHA-256 goes to `erasure_jobs.certificate_sha256`;
- the replay entry under `<tenant>/erasure-replay/<job id>`: the job, the approving DPO, the completion time,
  the subject's hashes and the version of the blind-index key that made them, no personal data. Every
  restore runs `erasure_replay.replay` against these before the database is used, because a backup taken
  before the erasure still holds the person (AC4);
- the job becomes `completed` and the request `completed`.

Both objects are written before the rows, under keys named by the job: a transaction that rolls back after
them leaves objects a retry overwrites, never a row pointing at nothing.

Not built: sending the certificate to the person. Their numbers and their account go in the database step,
so there is no address left to send it to; the DPO hands it over from the request (data LLD 5.3 says
"through an OTP-protected link", which needs a contact that outlives the erasure).
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final
from uuid import uuid7
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import select

from clinic.care.infra.models import Document
from clinic.compliance.app.erasure_db import Subject
from clinic.compliance.infra.certificate_pdf import CertificateContent, StoreLine, render_certificate
from clinic.compliance.infra.models import ErasureJob, ErasureStep, RightsRequest
from clinic.db.models import ClinicSettings, Organisation
from clinic.shared.crypto import TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.object_store import ListableObjectStore, ObjectKey, ObjectStore

log = structlog.get_logger(__name__)

CERTIFICATES: Final = "erasure-certificates"
REPLAY: Final = "erasure-replay"
REPLAY_VERSION: Final = 2  # 2 adds hash_key_version
CONTENT_TYPE: Final = "application/pdf"
DEADLINE: Final = timedelta(days=30)  # NFR-PRIV-5
BACKUPS_KEPT_DAYS: Final = 35  # HLD 8.6
HASH_DOMAIN: Final = "erasure_subject"

STORES: Final = {
    "checkpoints": "Assistant conversation memory",
    "langfuse_traces": "AI traces",
    "eval_cases": "AI evaluation examples",
    "vectors": "Knowledge search index",
    "recordings": "Call recordings",
    "transcripts": "Call transcripts and conversation summaries",
    "s3_objects": "The person's own files (chat media, exports, support attachments)",
    "caches": "Caches",
    "his_notice": "Notice to the hospital information system",
    "db_rows": "Database records",
}
RESULTS: Final = {
    "done": "erased",
    "not_applicable": "nothing held",
    "skipped_legal_hold": "kept under a legal hold",
}
REASONS: Final = {
    "no_traces_recorded": "No AI traces were recorded for this hospital.",
    "no_shared_cache": "No shared cache is in use.",
    "no_connector": "No hospital information system is connected.",
}
KEPT_ROWS: Final = (
    "Records that also concern another person under a legal hold were kept with that hold: {items}."
)
RETAINED: Final = (
    "Clinical records (retention class RC-CLIN), payment and claim records (RC-FIN) and the complaint "
    "register are kept under the hospital's legal duty to retain them, with only the name, date of birth "
    "and hospital record numbers they need, until the retention period the hospital set for each ends."
)
STATEMENTS: Final = (
    "This certificate holds no erased value. The subject reference is a keyed one-way hash.",
    f"Backups are not edited: they age out within {BACKUPS_KEPT_DAYS} days, and until then every restore "
    "re-applies this erasure before the database is used.",
    "Queue messages hold no personal content. Logs hold pseudonymous ids only and are kept as Indian law "
    "requires. The activity log keeps pseudonymous entries: it is never rewritten.",
    "Messages on the person's own phone and in Meta's or Telegram's systems are outside the hospital's "
    "systems.",
)


@dataclass(frozen=True, slots=True)
class SubjectHashes:
    values: Mapping[str, str]  # "subject" (the patient) and "account" (the holder), whichever the subject has
    key_version: int  # the blind-index key that made them: a restored copy without it cannot match them


def subject_hashes(keys: TenantKeys, subject: Subject) -> SubjectHashes:
    """The subject's ids under the tenant's blind-index key: the audit row's and the replay entry's hash."""
    indexes = {
        name: keys.blind_index(HASH_DOMAIN, str(value))
        for name, value in (("subject", subject.patient_id), ("account", subject.account_holder_id))
        if value is not None
    }
    if not indexes:
        raise ValueError("an erasure subject has a patient or an account")
    (version,) = {index.key_version for index in indexes.values()}
    return SubjectHashes({name: index.value.hex() for name, index in indexes.items()}, version)


async def issue(
    uow: UnitOfWork,
    job: ErasureJob,
    row: RightsRequest,
    steps: Mapping[str, ErasureStep],
    hashes: SubjectHashes,
    *,
    objects: ObjectStore,
    replay_log: ListableObjectStore,
    now: datetime,
) -> Document:
    session = uow.session
    organisation = await session.scalar(select(Organisation))
    zone = ZoneInfo(await session.scalar(select(ClinicSettings.timezone)) or "Asia/Kolkata")
    approved_at = job.created_at
    content = CertificateContent(
        hospital_name=organisation.legal_name if organisation is not None else "Hospital",
        reference=row.reference,
        subject_hash=hashes.values.get("subject") or hashes.values["account"],
        approved_at=approved_at.astimezone(zone),
        deadline=(approved_at + DEADLINE).astimezone(zone),
        issued_at=now.astimezone(zone),
        stores=[_line(name, steps[name], zone) for name in STORES],
        kept=kept_lines(steps),
        statements=STATEMENTS,
    )
    data = render_certificate(content)
    key = ObjectKey(job.tenant_id, CERTIFICATES, job.id)
    await objects.put(key, data)
    await replay_log.put(ObjectKey(job.tenant_id, REPLAY, job.id), replay_entry(job, hashes, now))
    digest = hashlib.sha256(data).digest()
    document = Document(
        id=uuid7(),
        patient_id=None,  # the certificate names no person
        kind="erasure_certificate",
        source="generated",
        object_key=str(key),
        content_type=CONTENT_TYPE,
        size_bytes=len(data),
        sha256=digest,
        scan_status="clean",  # made here from our own records, never uploaded
    )
    session.add(document)
    await session.flush()
    job.status, job.completed_at = "completed", now
    job.certificate_document_id, job.certificate_sha256 = document.id, digest
    row.status, row.completed_at = "completed", now
    row.version += 1
    log.info("erasure_certificate_issued", on_time=now <= approved_at + DEADLINE, bytes=len(data))
    return document


def replay_entry(job: ErasureJob, hashes: SubjectHashes, now: datetime) -> bytes:
    entry = {
        "schema_version": REPLAY_VERSION,
        "kind": "subject",
        "tenant_id": str(job.tenant_id),
        "erasure_job_id": str(job.id),
        "approved_by": str(job.approved_by),
        "completed_at": now.isoformat(),
        "subject_hash": dict(hashes.values),
        "hash_key_version": hashes.key_version,
    }
    return json.dumps(entry, sort_keys=True).encode()


def _line(name: str, step: ErasureStep, zone: ZoneInfo) -> StoreLine:
    result: dict[str, Any] = step.evidence_doc.get("result") or {}
    if step.status == "not_applicable":
        detail = REASONS.get(str(result.get("reason")), "The person had nothing in this store.")
    elif name == "db_rows":
        detail = f"{step.items_affected or 0} rows changed; checked afterwards: no identifier left."
    elif name in {"recordings", "s3_objects"}:
        detail = f"{step.items_affected or 0} removed, every version; checked afterwards: none left."
    elif name == "vectors" and result.get("searched") == "no_phone_on_record":
        detail = "No number of the person's was on record to search for."
    elif name == "vectors":
        detail = "Searched for every form of the person's numbers; none is in the index."
    else:
        detail = f"{step.items_affected or 0} removed."
    finished = step.finished_at.astimezone(zone) if step.finished_at else None
    return StoreLine(STORES[name], RESULTS.get(step.status, step.status), finished, detail)


def kept_lines(steps: Mapping[str, ErasureStep]) -> list[str]:
    """What was kept, and why: rows kept with another party's hold, and records kept under a legal duty
    (AC3)."""
    kept: dict[str, int] = {}
    retained = False
    for step in steps.values():
        result: dict[str, Any] = step.evidence_doc.get("result") or {}
        for kind, count in (result.get("kept_for_holds") or {}).items():
            kept[kind] = kept.get(kind, 0) + int(count)
        retained = retained or bool(result.get("identity_retained"))
    lines = []
    if items := ", ".join(
        f"{count} {kind.replace('_', ' ')}" for kind, count in sorted(kept.items()) if count
    ):
        lines.append(KEPT_ROWS.format(items=items))
    if retained:
        lines.append(RETAINED)
    return lines
