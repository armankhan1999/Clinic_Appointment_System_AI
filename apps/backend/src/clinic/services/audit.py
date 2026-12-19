"""Append-only audit trail of agent tool calls and data changes (FR-10, E7-S2)."""

import hashlib
import json
from collections.abc import Mapping
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from clinic.db.models import AuditLog
from clinic.observability import request_id_var
from clinic.shared.origin import Origin

type ActorType = Literal["agent", "staff", "system", "patient_button"]

# E7-S2-AC2 and NFR-06: the audit log never holds chat text or personal details.
FORBIDDEN_KEYS = frozenset({"text", "message", "name", "phone", "full_name"})


class ForbiddenAuditFieldError(ValueError):
    """An audit payload contained a field that could carry chat text or personal data."""


def _check_keys(value: Any) -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            if key in FORBIDDEN_KEYS:
                raise ForbiddenAuditFieldError(f"audit args must not contain {key!r}")
            _check_keys(nested)
    elif isinstance(value, list | tuple):
        for item in value:
            _check_keys(item)


class AuditService:
    @staticmethod
    def record(
        session: AsyncSession,
        *,
        actor_type: ActorType,
        actor_id: str | None,
        action: str,
        args: Mapping[str, Any],
        result: str,
        patient_id: UUID | None,
        latency_ms: int | None,
        request_id: str | None = None,
    ) -> None:
        """Add an audit row to the caller's transaction, so it commits or rolls back with the change."""
        _check_keys(args)
        session.add(
            AuditLog(
                actor_type=actor_type,
                actor_id=actor_id,
                action=action,
                args_json=dict(args),
                result=str(result),
                patient_id=patient_id,
                latency_ms=latency_ms,
                request_id=request_id or request_id_var.get(),
            )
        )


def fingerprint(values: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of `values`. Change audits keep this, not the text that changed."""
    return hashlib.sha256(
        json.dumps(values, sort_keys=True, separators=(",", ":"), default=_canonical).encode()
    ).hexdigest()


def _canonical(value: object) -> object:
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, UUID | Decimal):
        return str(value)
    if isinstance(value, frozenset | set | tuple):
        return sorted(value) if isinstance(value, frozenset | set) else list(value)
    raise TypeError(f"{type(value).__name__} cannot be fingerprinted")


def record_change(
    session: AsyncSession,
    *,
    actor_id: UUID,
    action: str,
    entity: str,
    entity_id: UUID | None,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    origin: Origin,
    details: Mapping[str, Any] | None = None,
) -> None:
    """A staff change of configuration: who, what and where from, with hashes of the before and after state.

    `details` holds codes and numbers only (changed key names, counts); the forbidden-keys guard still runs.
    """
    AuditService.record(
        session,
        actor_type="staff",
        actor_id=str(actor_id),
        action=action,
        args={
            "entity": entity,
            "entity_id": None if entity_id is None else str(entity_id),
            "before_hash": fingerprint(before),
            "after_hash": fingerprint(after),
            "ip": origin.ip,
            "user_agent": origin.user_agent,
            **(details or {}),
        },
        result="OK",
        patient_id=None,
        latency_ms=None,
    )
