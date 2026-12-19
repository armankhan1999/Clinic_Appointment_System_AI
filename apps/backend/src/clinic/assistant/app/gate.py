"""Before every model call: the tenant's AI switch and its limits (P6-S08-T01, T03; backend LLD 9.4 steps 3
and 5, 9.10; NFR-AI-4).

`TenantAiGate` implements `assistant.contracts.AiGate`. What it answers, per tenant:

- AI switched off (`tenant_controls.ai_enabled`): refused at once. The switch and the day's token total are
  read together at most every 30 s, so a switch made in another process takes effect within 60 s; the
  process that made it drops its copy at once (`invalidate`).
- Tokens of the tenant's day (its own time zone, on the database's clock) at or over the budget: refused at
  once, for no slot frees within the wait.
- Model calls of the last 60 s at the limit: waits up to 10 s for a slot to free, then refuses (P6-S08-AC1).
  A slot that cannot free within the wait is refused without waiting.
- The database cannot be read: the last answer stands for up to 10 minutes; after that, or with none, the
  gate refuses as if AI were off, so an outage never lets calls run without their switch.

The design keeps these buckets in Valkey (`shared/ratelimit.py`, P2-S08), shared by every process. Valkey is
not set up yet (decision D-69: local adapters), so the per-minute window lives in this process: with N
processes a tenant can make up to N times the limit. The token budget is shared through the database total
but counts other processes' calls only at the next read, so it is a soft limit that can be passed by up to
30 s of calls.

The limits are platform defaults for every tenant (values Proposed in P6-S08) until the plan catalogue
carries them as limit features; Entitlements.limit() then supplies per-plan values.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Final, Protocol
from uuid import UUID

import structlog

from clinic.assistant.contracts import Admission
from clinic.shared.observability import safe_exception_fields
from clinic.shared.tenancy import TenantContext, current_tenant

log = structlog.get_logger(__name__)

CALLS_PER_MINUTE: Final = 60  # P6-S08-AC1 (Proposed)
DAILY_TOKENS: Final = 20_000_000  # per tenant and day (Proposed); about 5,000 booking chats
WAIT_S: Final = 10.0  # P6-S08-AC1: a turn over the limit waits this long, then gets the menu
STATE_TTL_S: Final = 30.0  # NFR-AI-4: the switch takes effect within 60 s
STALE_LIMIT_S: Final = 600.0
# Between reads for one tenant while the database cannot be read: calls answer at once and do not pile up.
RETRY_AFTER_FAILURE_S: Final = 5.0
WINDOW_S: Final = 60.0
MAX_TENANTS: Final = 1000  # as Entitlements: five times the tenants the pooled database is sized for


@dataclass(frozen=True, slots=True)
class TenantAiState:
    ai_enabled: bool
    tokens_today: int


class AiStateStore(Protocol):
    async def read(self, ctx: TenantContext) -> TenantAiState:
        """The tenant's switch and today's token total, as the database has them now."""
        ...


@dataclass(slots=True)
class _Slot:
    state: TenantAiState | None = None
    read_at: float = -math.inf
    retry_at: float = -math.inf
    spent: int = 0  # tokens counted here since the last read
    calls: deque[float] = field(default_factory=deque)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class TenantAiGate:
    def __init__(
        self,
        store: AiStateStore,
        *,
        calls_per_minute: int = CALLS_PER_MINUTE,
        daily_tokens: int = DAILY_TOKENS,
        wait_s: float = WAIT_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._store = store
        self._calls_per_minute = calls_per_minute
        self._daily_tokens = daily_tokens
        self._wait_s = wait_s
        self._clock = clock
        self._sleep = sleep
        self._slots: OrderedDict[UUID, _Slot] = OrderedDict()  # least recently used first

    async def admit(self) -> Admission:
        ctx = current_tenant()
        slot = self._slot(ctx.tenant_id)
        state = await self._state(ctx, slot)
        if state is None or not state.ai_enabled:
            return self._refused(Admission("ai_off"))
        if state.tokens_today + slot.spent >= self._daily_tokens:
            return self._refused(Admission("token_budget"))
        started = self._clock()
        deadline = started + self._wait_s
        while True:
            now = self._clock()
            while slot.calls and slot.calls[0] <= now - WINDOW_S:
                slot.calls.popleft()
            if len(slot.calls) < self._calls_per_minute:
                slot.calls.append(now)
                return Admission(None, waited_ms=int((now - started) * 1000))
            frees_at = slot.calls[0] + WINDOW_S
            if frees_at > deadline:
                return self._refused(Admission("rate_limited", waited_ms=int((now - started) * 1000)))
            await self._sleep(frees_at - now)

    async def ai_enabled(self) -> bool:
        ctx = current_tenant()
        state = await self._state(ctx, self._slot(ctx.tenant_id))
        return state is not None and state.ai_enabled

    def invalidate(self, tenant_id: UUID) -> None:
        slot = self._slots.get(tenant_id)
        if slot is not None:
            slot.read_at = -math.inf

    def spent(self, tenant_id: UUID, tokens: int) -> None:
        self._slot(tenant_id).spent += tokens

    def _slot(self, tenant_id: UUID) -> _Slot:
        slot = self._slots.get(tenant_id)
        if slot is None:
            slot = self._slots[tenant_id] = _Slot()
            if len(self._slots) > MAX_TENANTS:
                self._slots.popitem(last=False)
        self._slots.move_to_end(tenant_id)
        return slot

    async def _state(self, ctx: TenantContext, slot: _Slot) -> TenantAiState | None:
        if self._clock() - slot.read_at < STATE_TTL_S:
            return slot.state
        if self._clock() < slot.retry_at:
            return self._stale(slot)
        # One read per tenant at a time; the callers waiting for it use its answer.
        async with slot.lock:
            if self._clock() - slot.read_at < STATE_TTL_S:
                return slot.state
            try:
                state = await self._store.read(ctx)
            except Exception as exc:  # any failure to read: the switch must not fail open
                log.warning("ai_state_unreadable", **safe_exception_fields(exc))
                slot.retry_at = self._clock() + RETRY_AFTER_FAILURE_S
                return self._stale(slot)
            slot.state, slot.read_at, slot.spent = state, self._clock(), 0
            return state

    def _stale(self, slot: _Slot) -> TenantAiState | None:
        return slot.state if self._clock() - slot.read_at < STALE_LIMIT_S else None

    @staticmethod
    def _refused(admission: Admission) -> Admission:
        # The log context carries the tenant and the request (P2-S02-AC5).
        log.info("ai_call_refused", refusal=admission.refusal, waited_ms=admission.waited_ms)
        return admission
