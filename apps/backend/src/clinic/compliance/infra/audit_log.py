"""`AuditWriter` over `audit_log` (backend LLD 6.4, 6.9): one row in the caller's transaction, with the actor,
tenant and request of the current tenant context, the entity, keyed hashes of the state before and after, and
the caller's address and browser. Values that identify a person never reach the row."""

import hashlib
import hmac
import json
from collections.abc import Mapping
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import AuditLog
from clinic.services.audit import FORBIDDEN_KEYS as PHASE1_FORBIDDEN_KEYS
from clinic.services.audit import ForbiddenAuditFieldError
from clinic.shared.api.client import ip_or_none
from clinic.shared.ports import AuditActorType, AuditEntry
from clinic.shared.tenancy import ActorKind, current_tenant

# Phase 1's list (services/audit.py:15) and what Phase 2 rows could otherwise carry (E06-S02-AC5, P8-S03-AC4).
FORBIDDEN_KEYS: Final = PHASE1_FORBIDDEN_KEYS | {
    "otp",
    "otp_code",
    "token",
    "session_token",
    "email",
    "date_of_birth",
    "address",
    "notes",
}
_ACTOR_TYPES: Final[Mapping[ActorKind, AuditActorType]] = {
    "staff": "staff",
    "patient": "patient",
    "channel_user": "patient",
    "operator": "staff",
    "system": "system",
}
MAX_USER_AGENT: Final = 300


def _check_keys(value: object) -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            if key in FORBIDDEN_KEYS:
                raise ForbiddenAuditFieldError(f"audit args must not contain {key!r}")
            _check_keys(nested)
    elif isinstance(value, list | tuple):
        for item in value:
            _check_keys(item)


class SqlAuditWriter:
    """Hashes are keyed: a plain hash of a date of birth or a name is quickly found by trying values."""

    def __init__(self, hash_key: bytes) -> None:
        self._key = hash_key

    def _digest(self, entry: AuditEntry, state: Mapping[str, object] | None) -> bytes | None:
        if state is None:
            return None
        canonical = json.dumps(
            {"entity": [entry.entity_type, entry.entity_id], "state": state},
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        )
        return hmac.digest(self._key, b"audit-state-v1\0" + canonical.encode(), hashlib.sha256)

    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        _check_keys(entry.args)
        ctx = current_tenant()
        session.add(
            AuditLog(
                actor_type=_ACTOR_TYPES[ctx.actor.kind],
                actor_id=ctx.actor.audit_id,
                action=entry.action,
                args_json=dict(entry.args),
                result=entry.result,
                patient_id=entry.patient_id,
                latency_ms=None,
                request_id=ctx.request_id,
                entity_type=entry.entity_type,
                entity_id=entry.entity_id,
                branch_id=entry.branch_id,
                before_hash=self._digest(entry, entry.before),
                after_hash=self._digest(entry, entry.after),
                ip=ip_or_none(entry.ip),
                user_agent=(entry.user_agent or None) and entry.user_agent[:MAX_USER_AGENT],
            )
        )
