"""The AI gate before every model call (P6-S08-AC1, AC2; NFR-AI-4): switch, minute window, daily tokens, and
failing closed when the switch cannot be read."""

import uuid

import pytest

from clinic.assistant.app.gate import STALE_LIMIT_S, STATE_TTL_S, TenantAiGate, TenantAiState
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

TENANT = uuid.UUID("00000000-0000-7000-8000-0000000000a1")
OTHER = uuid.UUID("00000000-0000-7000-8000-0000000000b2")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class Store:
    def __init__(self, state: TenantAiState) -> None:
        self.state: TenantAiState | None = state
        self.reads = 0

    async def read(self, ctx: TenantContext) -> TenantAiState:
        self.reads += 1
        if self.state is None:
            raise ConnectionError("database unreachable")
        return self.state


def context(tenant: uuid.UUID = TENANT) -> TenantContext:
    return TenantContext(
        tenant_id=tenant, actor=Actor(kind="system", audit_id="test"), source="job", request_id="t"
    )


def gate(
    store: Store, clock: Clock, *, calls_per_minute: int = 60, daily_tokens: int = 20_000_000
) -> TenantAiGate:
    return TenantAiGate(
        store,
        calls_per_minute=calls_per_minute,
        daily_tokens=daily_tokens,
        wait_s=10.0,
        clock=clock,
        sleep=clock.sleep,
    )


async def test_ai_switched_off_is_refused_at_once() -> None:
    clock = Clock()
    with tenant_scope(context()):
        admission = await gate(Store(TenantAiState(False, 0)), clock).admit()
    assert admission.refusal == "ai_off"
    assert clock.slept == []


async def test_the_daily_token_budget_refuses_including_calls_counted_since_the_last_read() -> None:
    clock = Clock()
    subject = gate(Store(TenantAiState(True, 900)), clock, daily_tokens=1000)
    with tenant_scope(context()):
        assert (await subject.admit()).allowed
        subject.spent(TENANT, 100)
        assert (await subject.admit()).refusal == "token_budget"


async def test_a_full_minute_waits_for_a_slot_then_refuses_when_none_frees_in_time() -> None:
    clock = Clock()
    subject = gate(Store(TenantAiState(True, 0)), clock, calls_per_minute=2)
    with tenant_scope(context()):
        assert (await subject.admit()).allowed
        clock.now += 55
        assert (await subject.admit()).allowed
        waited = await subject.admit()  # the first call frees 5 s from now
        assert waited.allowed
        assert waited.waited_ms == 5000
        refused = await subject.admit()  # the next slot frees in 55 s, past the 10 s wait
    assert refused.refusal == "rate_limited"
    assert clock.slept == [5.0]


async def test_one_tenant_at_its_limit_does_not_limit_another() -> None:
    clock = Clock()
    subject = gate(Store(TenantAiState(True, 0)), clock, calls_per_minute=1)
    with tenant_scope(context()):
        assert (await subject.admit()).allowed
    with tenant_scope(context(OTHER)):
        assert (await subject.admit()).allowed


async def test_a_switch_made_elsewhere_applies_after_the_cache_and_at_once_here() -> None:
    clock = Clock()
    store = Store(TenantAiState(True, 0))
    subject = gate(store, clock)
    with tenant_scope(context()):
        assert (await subject.admit()).allowed
        store.state = TenantAiState(False, 0)
        assert (await subject.admit()).allowed  # still cached
        clock.now += STATE_TTL_S
        assert (await subject.admit()).refusal == "ai_off"
        store.state = TenantAiState(True, 0)
        subject.invalidate(TENANT)
        assert (await subject.admit()).allowed


@pytest.mark.parametrize(("age", "allowed"), [(STATE_TTL_S + 1, True), (STALE_LIMIT_S + 1, False)])
async def test_an_unreadable_switch_keeps_the_last_answer_for_a_while_then_fails_closed(
    age: float, allowed: bool
) -> None:
    clock = Clock()
    store = Store(TenantAiState(True, 0))
    subject = gate(store, clock)
    with tenant_scope(context()):
        assert (await subject.admit()).allowed
        store.state = None
        clock.now += age
        assert (await subject.admit()).allowed is allowed


async def test_with_no_answer_ever_read_an_outage_means_ai_off() -> None:
    clock = Clock()
    store = Store(TenantAiState(True, 0))
    store.state = None
    with tenant_scope(context()):
        assert (await gate(store, clock).admit()).refusal == "ai_off"
