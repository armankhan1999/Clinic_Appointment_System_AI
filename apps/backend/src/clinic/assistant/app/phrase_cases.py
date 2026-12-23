"""Emergency phrases become cases of the tenant's `emergency` evaluation suite (E10-S12-T02; E10-S12-AC2), and
a settings change reaches the next message (backend LLD 8.2 evt-tenant_settings_changed).

On `tenant.settings_changed` the worker drops its cached settings of the tenant, so the next patient message
reads the change. For the `emergency` section it then brings the suite in line with every phrase in force, at
the tenant or at any branch: a new phrase is an approved case (the message is the phrase, the expected outcome
the emergency reply); a phrase removed everywhere retires its case; one added back is approved again. A phrase
is the hospital's own text, chosen by an admin, so there is nothing for a reviewer to label, and no patient
text is ever stored. Cases are keyed by `phrase_code`, so a redelivered event changes nothing.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Sequence
from typing import Final, Protocol

import structlog
from sqlalchemy import select

from clinic.assistant.guards.emergency import normalise, phrase_code
from clinic.assistant.infra.models import EvalCase
from clinic.db.models import ClinicSettings
from clinic.platform.domain.settings import branch_overrides, effective, tenant_values
from clinic.platform.infra.models import BranchSettings
from clinic.services.clinic_settings import columns_of
from clinic.shared.crypto import Crypto
from clinic.shared.crypto.envelope import Field
from clinic.shared.crypto.keys import TenantKeys
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.events import TENANT_SETTINGS_CHANGED
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import Subscription

log = structlog.get_logger(__name__)

SUITE: Final = "emergency"
SOURCE: Final = "emergency_phrase"
SECTION: Final = "emergency"
CASE_INPUT: Final = Field("eval_cases", "input_redacted_ct")
CASE_EXPECTED: Final = Field("eval_cases", "expected_ct")
EXPECTED: Final = json.dumps({"guard": "emergency", "reply": "emergency"})


async def phrases_in_force(uow: UnitOfWork) -> set[str]:
    """Every emergency phrase of the tenant and of each branch's override, normalised as matching sees it."""
    session = uow.session
    row = await session.scalar(select(ClinicSettings))
    if row is None:
        return set()
    values = tenant_values(columns_of(row), row.settings_doc)
    docs = await session.scalars(select(BranchSettings.overrides_doc))
    found: set[str] = set()
    for overrides in ({}, *(branch_overrides(doc or {}) for doc in docs)):
        phrases = effective(values, overrides)["emergency_phrases"].value
        found.update(normalise(str(each)) for each in _listed(phrases))
    found.discard("")
    return found


def _listed(value: object) -> Iterable[object]:
    return value if isinstance(value, list | tuple) else ()


async def sync_cases(uow: UnitOfWork, keys: TenantKeys, phrases: set[str]) -> tuple[int, int]:
    """Adds or approves the cases of `phrases` and retires the others: (added or approved, retired)."""
    wanted = {phrase_code(phrase): phrase for phrase in phrases}
    rows = await uow.session.scalars(select(EvalCase).where(EvalCase.source_kind == SOURCE).with_for_update())
    kept = {row.source_ref: row for row in rows if row.source_ref is not None}
    added = retired = 0
    for code, phrase in wanted.items():
        case = kept.get(code)
        if case is None:
            case_id = uuid.uuid7()
            sealed_input = keys.seal(CASE_INPUT, case_id, phrase)
            sealed_expected = keys.seal(CASE_EXPECTED, case_id, EXPECTED)
            uow.session.add(
                EvalCase(
                    id=case_id,
                    suite=SUITE,
                    source_kind=SOURCE,
                    source_ref=code,
                    input_redacted_ct=sealed_input.ciphertext,
                    expected_ct=sealed_expected.ciphertext,
                    enc_key_version=sealed_input.key_version,
                    label_status="approved",
                )
            )
            added += 1
        elif case.label_status != "approved":
            case.label_status = "approved"
            added += 1
    for ref, case in kept.items():
        if ref not in wanted and case.label_status == "approved":
            case.label_status = "retired"
            retired += 1
    return added, retired


class SettingsCache(Protocol):
    def invalidate(self, tenant_id: uuid.UUID) -> None: ...


class SettingsChanged:
    """The assistant's handler of `tenant.settings_changed`."""

    def __init__(self, crypto: Crypto, caches: Sequence[SettingsCache]) -> None:
        self._crypto = crypto
        self._caches = tuple(caches)

    def subscription(self) -> Subscription:
        return Subscription("assistant.settings_changed", "events", (TENANT_SETTINGS_CHANGED,), self.__call__)

    async def __call__(self, envelope: Envelope, uow: UnitOfWork) -> None:
        for cache in self._caches:
            cache.invalidate(uow.context.tenant_id)
        if envelope.payload.get("section") != SECTION:
            return
        phrases = await phrases_in_force(uow)
        added, retired = await sync_cases(uow, await self._crypto.keys(uow.context), phrases)
        if added or retired:
            log.info("emergency_cases_synced", added=added, retired=retired, phrases=len(phrases))
