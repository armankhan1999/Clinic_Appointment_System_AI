"""Which hospital a patient-facing host belongs to (P8-S01-T02; backend LLD 6.3; security CTL-75)."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal
from uuid import UUID

# The hosts `ck_tenant_domains_host` can hold, with the port a browser adds when it is not the default one.
_HOST: Final = re.compile(r"([a-z0-9.-]{4,253})(?::[0-9]{1,5})?")

type Refusal = Literal["malformed_host", "unknown_host", "not_a_patient_host", "tenant_not_active"]


@dataclass(frozen=True, slots=True)
class HostedTenant:
    """The tenant of a registered, verified host."""

    tenant_id: UUID
    domain_kind: str  # patient_web, staff_web or widget_origin
    status: str
    db_route: str
    default_locale: str


@dataclass(frozen=True, slots=True)
class PublicProfile:
    """What a hospital tells anyone. Its settings also hold internal limits and phrases; they stay out."""

    name: str
    phone: str
    address: str
    front_desk_hours: str
    timezone: str


def requested_host(host_headers: Sequence[str]) -> str | None:
    """The host of a request with exactly one well-formed Host header."""
    if len(host_headers) != 1:
        return None
    match = _HOST.fullmatch(host_headers[0].lower())
    return match[1] if match is not None else None


def refusal(found: HostedTenant | None) -> Refusal | None:
    """Why this host gets no patient site; None when it does."""
    if found is None:
        return "unknown_host"
    if found.domain_kind != "patient_web":
        return "not_a_patient_host"
    return None if found.status == "active" else "tenant_not_active"
