"""The runtime check of plan entitlements, behind a per-tenant cache that fails safely (P2-S07-T02; ADR-227;
backend LLD 6.11, 11.3).

One `Entitlements` per process, used from its event loop. What a check answers, by the age of the tenant's
cached rows:

- under 60 s: from the cache, with no query.
- 60 s or more: after one query, shared by every check waiting for that tenant.
- the database cannot be reached: from the last known rows until they are 10 minutes old. After that, or with
  no rows at all, only what every plan includes is on (P2-S07-AC5), unless the last known rows show an
  override that turned it off. "Every plan" comes from the newest catalogue this process has read; a process
  that has read none refuses everything, because it cannot tell a paid feature from one in every plan.

An override's or pilot's start and end are checked at every read, on the database's clock: the `as_of` of the
query plus the time since. The process's own wall clock is never used, so a wrong one cannot lengthen a grant.
"""

import asyncio
import time
from collections import OrderedDict
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Final, Literal, Protocol
from uuid import UUID

import structlog

from clinic.platform.domain.entitlements import EntitlementSnapshot, Feature, FeatureKind, Grant
from clinic.shared.db.unreachable import database_sqlstate, is_database_unreachable
from clinic.shared.errors import FeatureNotInPlan
from clinic.shared.observability import safe_exception_fields
from clinic.shared.tenancy import TenantContext, current_tenant

log = structlog.get_logger(__name__)

FRESH_SECONDS: Final = 60.0
STALE_LIMIT_SECONDS: Final = 600.0
# Between attempts for one tenant while the database is down: checks answer at once instead of each waiting
# for a connection, and a database that is coming back is not flooded.
RETRY_AFTER_FAILURE_SECONDS: Final = 5.0
# How long a check waits for the query before it falls back; the drivers' own timeouts add up to 35 s.
REFRESH_TIMEOUT_SECONDS: Final = 5.0
# Five times the tenants the pooled database is sized for (NFR-SCAL-1: 200).
MAX_TENANTS: Final = 1000
MAX_LOGGED_CODE: Final = 64  # the longest code the catalogue can hold (ck_features_code)

# P2-S07-AC2: a feature in the plan that the hospital's admin turned off, told apart from one the plan lacks.
type FeatureState = Literal["on", "not_in_plan", "off_by_admin"]


class EntitlementStore(Protocol):
    async def load(self, ctx: TenantContext) -> EntitlementSnapshot:
        """The catalogue and the rows of `ctx`'s tenant, never another's."""
        ...


@dataclass(slots=True)
class _Slot:
    """One tenant's cached rows. A slot dropped from the cache may still be filled by a query that is
    running; only the checks already waiting for that query see it."""

    snapshot: EntitlementSnapshot | None = None
    loaded_at: float = 0.0
    failed_at: float | None = None
    refresh: asyncio.Task[Exception | None] | None = None

    def age(self, now: float) -> float | None:
        return None if self.snapshot is None else now - self.loaded_at

    def is_due(self, now: float) -> bool:
        if self.failed_at is not None and now - self.failed_at < RETRY_AFTER_FAILURE_SECONDS:
            return False
        age = self.age(now)
        return age is None or age >= FRESH_SECONDS

    def is_usable(self, now: float) -> bool:
        age = self.age(now)
        return age is not None and age <= STALE_LIMIT_SECONDS


@dataclass(frozen=True, slots=True)
class _Answer:
    enabled: bool = False
    limit: int = 0
    name: str | None = None
    confirmed: bool = True  # False when an outage, not the tenant's plan, decided


class Entitlements:
    """`require` and `limit` for the current tenant, taken from the tenant context only."""

    def __init__(
        self,
        store: EntitlementStore,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_tenants: int = MAX_TENANTS,
    ) -> None:
        self._store = store
        self._clock = clock
        self._max_tenants = max_tenants
        self._slots: OrderedDict[UUID, _Slot] = OrderedDict()  # least recently used first
        self._catalogue: Mapping[str, Feature] = {}
        self._catalogue_read_at = float("-inf")
        # The event loop keeps only weak references to its tasks.
        self._refreshes: set[asyncio.Task[Exception | None]] = set()

    async def require(self, code: str) -> None:
        """Raise `FeatureNotInPlan` (403) unless the current tenant has the switch `code`.

        Call it before opening a unit of work: a check may wait for a query on a second connection.
        """
        answer = await self._answer(code, "switch")
        if not answer.enabled:
            raise FeatureNotInPlan(code, name=answer.name, confirmed=answer.confirmed)

    async def limit(self, code: str) -> int:
        """The current tenant's ceiling for the limit `code`; 0 when it has none."""
        return (await self._answer(code, "limit")).limit

    async def enabled(self) -> list[str]:
        """Every switch the current tenant has, for a screen to show or hide what the plan includes. A route
        still checks its own with `require`."""
        slot = await self._current_slot(current_tenant())
        features = slot.snapshot.features if slot.snapshot is not None else self._catalogue
        switches = sorted(code for code, feature in features.items() if feature.kind == "switch")
        return [code for code in switches if self._evaluate(slot, code, "switch").enabled]

    async def states(self, switched_off: Collection[str] = ()) -> dict[str, FeatureState]:
        """Every switch of the catalogue for the current tenant: `on`, `not_in_plan`, or `off_by_admin` when
        the plan includes it but `switched_off` (the hospital's own switches, off for every branch) names it
        (P2-S07-AC2). A screen shows these; a route still checks its own with `require`."""
        slot = await self._current_slot(current_tenant())
        features = slot.snapshot.features if slot.snapshot is not None else self._catalogue
        states: dict[str, FeatureState] = {}
        for code in sorted(code for code, feature in features.items() if feature.kind == "switch"):
            if not self._evaluate(slot, code, "switch").enabled:
                states[code] = "not_in_plan"
            else:
                states[code] = "off_by_admin" if code in switched_off else "on"
        return states

    def invalidate(self, tenant_id: UUID) -> None:
        """Drop one tenant's cached rows: the handler of `tenant.entitlements_changed`, for this process.

        The next check reads again. A query already running fills only the slot dropped here.
        """
        self._slots.pop(tenant_id, None)

    async def _answer(self, code: str, kind: FeatureKind) -> _Answer:
        return self._evaluate(await self._current_slot(current_tenant()), code, kind)

    def _evaluate(self, slot: _Slot, code: str, kind: FeatureKind) -> _Answer:
        now = self._clock()
        grant: Grant | None = None
        if slot.snapshot is not None:
            at = slot.snapshot.as_of + timedelta(seconds=now - slot.loaded_at)
            grant = slot.snapshot.grant_for(code, at)
        confirmed = slot.snapshot is not None and slot.is_usable(now)
        features = slot.snapshot.features if slot.snapshot is not None and confirmed else self._catalogue
        feature = features.get(code)
        if feature is None or feature.kind != kind:
            if features:  # without a catalogue every code is unknown, and the failed refresh is logged
                log.error("entitlement_code_unknown", feature=code[:MAX_LOGGED_CODE], expected=kind)
            return _Answer(confirmed=confirmed)
        if confirmed:
            return _held(code, feature, grant)
        switched_off = grant is not None and grant.source == "override" and not grant.enabled
        enabled = feature.in_every_plan and not switched_off
        return _Answer(enabled, feature.lowest_limit if enabled else 0, feature.name, confirmed=False)

    async def _current_slot(self, ctx: TenantContext) -> _Slot:
        slot = self._slots.setdefault(ctx.tenant_id, _Slot())
        self._slots.move_to_end(ctx.tenant_id)
        if len(self._slots) > self._max_tenants:
            self._slots.popitem(last=False)
        if slot.is_due(self._clock()):
            if slot.refresh is None:
                slot.refresh = asyncio.create_task(self._refresh(slot, ctx), name="entitlements-refresh")
                self._refreshes.add(slot.refresh)
                slot.refresh.add_done_callback(self._refreshes.discard)
            bug = await asyncio.shield(slot.refresh)  # a cancelled check leaves the query to the others
            if bug is not None:
                raise bug
        return slot

    async def _refresh(self, slot: _Slot, ctx: TenantContext) -> Exception | None:
        """Fill the slot. A code or schema bug is returned for every waiting check to raise, not raised here:
        asyncio prints the text of a task's error when nobody is left waiting for it.
        """
        started = self._clock()
        try:
            async with asyncio.timeout(REFRESH_TIMEOUT_SECONDS):
                snapshot = await self._store.load(ctx)
        except Exception as exc:
            if not is_database_unreachable(exc):
                log.error("entitlements_refresh_broken", **_safe_fields(exc))
                return exc
            slot.failed_at = self._clock()
            self._log_unreachable(slot, exc)
            return None
        finally:
            slot.refresh = None
        slot.snapshot, slot.loaded_at, slot.failed_at = snapshot, started, None
        if started >= self._catalogue_read_at:
            self._catalogue, self._catalogue_read_at = snapshot.features, started
        return None

    def _log_unreachable(self, slot: _Slot, exc: Exception) -> None:
        now = self._clock()
        age = slot.age(now)
        fields = {"age_seconds": None if age is None else int(age), **_safe_fields(exc)}
        if slot.is_usable(now):
            log.warning("entitlements_refresh_failed", serving="last_known", **fields)
        else:
            serving = "every_plan_features" if self._catalogue else "nothing"
            log.error("entitlements_refresh_failed", serving=serving, **fields)


def _safe_fields(exc: Exception) -> dict[str, Any]:
    return {"sqlstate": database_sqlstate(exc), **safe_exception_fields(exc)}


def _held(code: str, feature: Feature, grant: Grant | None) -> _Answer:
    if grant is None or not grant.enabled:
        return _Answer(name=feature.name)
    if feature.kind == "limit" and grant.limit is None:
        # No ceiling was recorded. Reading that as "unlimited" would turn a forgotten value into a gift.
        log.error("entitlement_limit_without_value", feature=code, source=grant.source)
    return _Answer(True, grant.limit or 0, feature.name)
