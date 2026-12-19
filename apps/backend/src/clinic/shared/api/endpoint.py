"""What every route declares about itself (backend LLD 6.2, 7.2; P2-S07-T03).

Each endpoint names its caller family, the plan feature it needs (None: every plan), how a repeated request
is made safe, and its rate-limit class, in one decorator placed below the router's:

    @router.post("/departments", status_code=201)
    @endpoint(auth="staff", entitlement="F1.departments", idempotency="key", rate_limit="W")
    async def create_department(...): ...

A test walks the route table and fails on a route without a declaration, so the API catalogue can be
generated from the code. The declaration documents the gate; the use case still calls
`Entitlements.require`, because the service layer is where plans are enforced (P2-S07) and a route-level
check would run before the caller is authenticated.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal

# Who may call: staff console, patient app, operations console, anyone (health, CSP reports), providers.
type Auth = Literal["staff", "patient", "ops", "public", "webhook"]
# Backend LLD 7.2 "Idem.": an Idempotency-Key header, a state machine, naturally idempotent, or nothing to
# make safe (reads, sign-in steps and previews: the catalogue's blank).
type Idempotency = Literal["key", "state", "natural", "none"]
# Backend LLD 7.2 rate-limit classes.
type RateClass = Literal["R", "W", "M", "A", "O", "P", "AI", "X", "S", "H", "I"]

_ATTRIBUTE: Final = "__clinic_endpoint__"


@dataclass(frozen=True, slots=True)
class EndpointSpec:
    auth: Auth
    entitlement: str | None
    idempotency: Idempotency
    rate_limit: RateClass


def endpoint[F: Callable[..., object]](
    *, auth: Auth, entitlement: str | None, idempotency: Idempotency, rate_limit: RateClass
) -> Callable[[F], F]:
    """Every argument is required, so a route says `entitlement=None` on purpose rather than by omission."""
    spec = EndpointSpec(auth, entitlement, idempotency, rate_limit)

    def declare(function: F) -> F:
        setattr(function, _ATTRIBUTE, spec)
        return function

    return declare


def spec_of(function: Callable[..., object]) -> EndpointSpec | None:
    spec = getattr(function, _ATTRIBUTE, None)
    return spec if isinstance(spec, EndpointSpec) else None
