"""Plan entitlements checked through a per-tenant cache (P2-S07-T02: P2-S07-AC1, AC5; ADR-227; backend LLD
6.11).

The fake store stands in for Postgres at the port; everything else is the code under test. The query, its
row-level security and a database that is really unreachable: tests/integration/test_entitlement_check.py.
"""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy.exc import ProgrammingError

from clinic.api.app import create_app
from clinic.observability import configure_logging
from clinic.platform.app import entitlements as module
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.domain.entitlements import EntitlementSnapshot, Feature, Grant, Source
from clinic.shared.errors import FeatureNotInPlan, MissingTenantContext, ProblemError
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

from .test_config import make_settings

TENANT_A = UUID("00000000-0000-7000-8000-00000000000a")
TENANT_B = UUID("00000000-0000-7000-8000-00000000000b")
TENANT_C = UUID("00000000-0000-7000-8000-00000000000c")
AS_OF = datetime(2027, 1, 14, 4, 30, tzinfo=UTC)
LONG_AGO = AS_OF - timedelta(days=90)
ERROR_TEXT = "could not connect as clinic_app to 10.0.0.7"  # database error text that must never be logged

VOICE, LANGUAGES, FAMILY, BRANCHES = "F11", "F10.regional", "F6", "limit.branches"
CATALOGUE = {
    VOICE: Feature(name="AI voice receptionist", kind="switch", in_every_plan=False, lowest_limit=0),
    LANGUAGES: Feature(name="Regional languages", kind="switch", in_every_plan=False, lowest_limit=0),
    FAMILY: Feature(name="Family booking", kind="switch", in_every_plan=True, lowest_limit=0),
    BRANCHES: Feature(name="Active branches", kind="limit", in_every_plan=True, lowest_limit=1),
}
NO_LONGER_IN_EVERY_PLAN = Feature(name="Family booking", kind="switch", in_every_plan=False, lowest_limit=0)


def grant(source: Source = "plan", *, enabled: bool = True, limit: int | None = None, **window: Any) -> Grant:
    return Grant(
        source=source,
        enabled=enabled,
        limit=limit,
        effective_from=window.get("starts", LONG_AGO),
        effective_to=window.get("ends"),
    )


def snapshot(
    features: dict[str, Feature] | None = None, **grants: Grant | tuple[Grant, ...]
) -> EntitlementSnapshot:
    codes = {"voice": VOICE, "languages": LANGUAGES, "family": FAMILY, "branches": BRANCHES}
    return EntitlementSnapshot(
        as_of=AS_OF,
        features=CATALOGUE if features is None else features,
        grants={codes[name]: row if isinstance(row, tuple) else (row,) for name, row in grants.items()},
    )


class FakeClock:
    def __init__(self) -> None:
        self.now = 5_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeStore:
    """Answers with what the database held when the query started; can be down, slow or broken."""

    def __init__(self, held: dict[UUID, EntitlementSnapshot]) -> None:
        self.held = held
        self.loads: list[UUID] = []
        self.error: Exception | None = None
        self.gate: asyncio.Event | None = None
        self.started = asyncio.Event()

    async def load(self, ctx: TenantContext) -> EntitlementSnapshot:
        self.loads.append(ctx.tenant_id)
        self.started.set()
        result, error, gate = self.held[ctx.tenant_id], self.error, self.gate
        if gate is not None:
            await gate.wait()
        if error is not None:
            raise error
        return result


def context(tenant_id: UUID) -> TenantContext:
    actor = Actor(kind="staff", audit_id="0193f6c2-7d1e-7000-8000-000000000001")
    return TenantContext(tenant_id=tenant_id, actor=actor, source="staff", request_id="req-12345678")


async def allowed(entitlements: Entitlements, code: str, tenant_id: UUID = TENANT_A) -> bool:
    with tenant_scope(context(tenant_id)):
        try:
            await entitlements.require(code)
        except FeatureNotInPlan:
            return False
    return True


async def limit(entitlements: Entitlements, code: str = BRANCHES, tenant_id: UUID = TENANT_A) -> int:
    with tenant_scope(context(tenant_id)):
        return await entitlements.limit(code)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store() -> FakeStore:
    """Tenant A is on a plan without voice; tenant B's plan has it."""
    return FakeStore(
        {
            TENANT_A: snapshot(voice=grant(enabled=False), family=grant(), branches=grant(limit=3)),
            TENANT_B: snapshot(voice=grant(), family=grant(), branches=grant(limit=25)),
            TENANT_C: snapshot(voice=grant()),
        }
    )


@pytest.fixture
def entitlements(store: FakeStore, clock: FakeClock) -> Entitlements:
    return Entitlements(store, clock=clock)


class Logs:
    def __init__(self, capsys: pytest.CaptureFixture[str]) -> None:
        self._capsys = capsys

    def events(self, name: str) -> list[dict[str, Any]]:
        text = self._capsys.readouterr().out
        assert ERROR_TEXT not in text
        lines = [json.loads(line) for line in text.splitlines() if line.startswith("{")]
        return [line for line in lines if line["event"] == name]


@pytest.fixture
def logs(capsys: pytest.CaptureFixture[str]) -> Logs:
    configure_logging("INFO")
    return Logs(capsys)


# --- P2-S07-AC1: a feature outside the plan is refused, by name ---


async def test_ac1_a_feature_outside_the_plan_is_refused_by_name(entitlements: Entitlements) -> None:
    with tenant_scope(context(TENANT_A)), pytest.raises(FeatureNotInPlan) as caught:
        await entitlements.require(VOICE)
    assert (caught.value.code, caught.value.status) == ("FEATURE_NOT_IN_PLAN", 403)
    assert caught.value.feature == VOICE
    assert caught.value.detail == "AI voice receptionist is not included in your hospital's plan."
    assert await allowed(entitlements, VOICE, TENANT_B)


async def test_ac1_the_api_answers_403_problem_json_with_the_code_and_the_feature(
    entitlements: Entitlements,
) -> None:
    app = create_app(make_settings())

    @app.get("/probe/voice")
    async def voice() -> dict[str, bool]:
        await entitlements.require(VOICE)
        return {"answered": True}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        with tenant_scope(context(TENANT_A)):
            refused = await client.get("/probe/voice", headers={"X-Request-ID": "req-voice-0001"})
        with tenant_scope(context(TENANT_B)):
            answered = await client.get("/probe/voice")
    assert refused.status_code == 403
    assert refused.headers["content-type"] == "application/problem+json"
    assert refused.json() == {
        "type": "urn:slotsense:problem:feature-not-in-plan",
        "title": "Not in plan",
        "status": 403,
        "detail": "AI voice receptionist is not included in your hospital's plan.",
        "instance": "/probe/voice",
        "code": "FEATURE_NOT_IN_PLAN",
        "request_id": "req-voice-0001",
        "retryable": False,
        "feature": VOICE,
        "confirmed": True,
    }
    assert (answered.status_code, answered.json()) == (200, {"answered": True})


async def test_ac2_a_feature_the_admin_switched_off_is_told_apart_from_one_outside_the_plan(
    entitlements: Entitlements,
) -> None:
    """P2-S07-AC2: voice in the plan but switched off by the hospital reads off_by_admin, not not_in_plan."""
    with tenant_scope(context(TENANT_B)):
        switched_off = await entitlements.states({VOICE})
        plain = await entitlements.states()
    with tenant_scope(context(TENANT_A)):
        outside = await entitlements.states({VOICE})
    assert (switched_off[VOICE], plain[VOICE], outside[VOICE]) == ("off_by_admin", "on", "not_in_plan")
    assert switched_off[FAMILY] == "on"
    assert BRANCHES not in switched_off, "limits are not switches"


async def test_an_extension_never_replaces_a_standard_member_of_the_problem_body() -> None:
    class QuotaReachedError(ProblemError):
        code, status, title = "PLAN_LIMIT_REACHED", 409, "Plan limit reached"

    app = create_app(make_settings())

    @app.get("/probe/problem")
    async def fail() -> None:
        raise QuotaReachedError(status=200, code="OK", title="Fine", feature=BRANCHES)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        body = (await client.get("/probe/problem")).json()
    assert (body["status"], body["code"], body["title"]) == (409, "PLAN_LIMIT_REACHED", "Plan limit reached")
    assert body["feature"] == BRANCHES


# --- override, then pilot, then plan (data LLD 3.2) ---

ON, OFF = True, False


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ((), OFF),
        ((grant("plan"),), ON),
        ((grant("plan", enabled=False), grant("pilot")), ON),
        ((grant("plan"), grant("pilot", enabled=False)), OFF),
        ((grant("pilot", enabled=False), grant("override"), grant("plan", enabled=False)), ON),
        ((grant("plan"), grant("pilot"), grant("override", enabled=False)), OFF),
        ((grant("plan"), grant("override", enabled=False, ends=AS_OF)), ON),
        ((grant("plan"), grant("override", enabled=False, starts=AS_OF + timedelta(days=1))), ON),
        # A plan row that ended yesterday but overlaps its successor: the later row is the current one.
        ((grant("plan", ends=AS_OF + timedelta(days=1)), grant("plan", enabled=False, starts=AS_OF)), OFF),
    ],
)
async def test_an_override_decides_before_a_pilot_and_a_pilot_before_the_plan(
    store: FakeStore, entitlements: Entitlements, rows: tuple[Grant, ...], expected: bool
) -> None:
    store.held[TENANT_A] = snapshot(voice=rows)
    assert await allowed(entitlements, VOICE) is expected


async def test_an_override_starts_and_ends_on_time_between_two_refreshes(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock
) -> None:
    """The window is checked at every read, so the cache never lengthens an override or a pilot."""
    starts, ends = AS_OF + timedelta(seconds=10), AS_OF + timedelta(seconds=30)
    store.held[TENANT_A] = snapshot(voice=grant("override", starts=starts, ends=ends))
    seen = []
    for _ in range(4):
        seen.append(await allowed(entitlements, VOICE))
        clock.advance(10)
    assert seen == [False, True, True, False]
    assert store.loads == [TENANT_A]


# --- limits ---


async def test_a_limit_comes_from_the_same_sources_and_is_zero_without_one(
    store: FakeStore, entitlements: Entitlements, logs: Logs
) -> None:
    assert (await limit(entitlements), await limit(entitlements, tenant_id=TENANT_B)) == (3, 25)
    assert await limit(entitlements, tenant_id=TENANT_C) == 0
    store.held[TENANT_A] = snapshot(branches=(grant(limit=3), grant("override", limit=5)))
    entitlements.invalidate(TENANT_A)
    assert await limit(entitlements) == 5
    store.held[TENANT_A] = snapshot(branches=(grant(limit=3), grant("override", enabled=False, limit=5)))
    entitlements.invalidate(TENANT_A)
    assert await limit(entitlements) == 0
    assert logs.events("entitlement_limit_without_value") == []


async def test_a_limit_row_without_a_value_grants_nothing_and_is_logged(
    store: FakeStore, entitlements: Entitlements, logs: Logs
) -> None:
    store.held[TENANT_A] = snapshot(branches=grant("override", limit=None))
    assert await limit(entitlements) == 0
    [event] = logs.events("entitlement_limit_without_value")
    assert (event["level"], event["feature"], event["source"]) == ("error", BRANCHES, "override")


# --- codes the catalogue does not have ---


@pytest.mark.parametrize("code", ["F99", "f11", "limit.branches", "x" * 500])
async def test_an_unknown_feature_is_refused_and_logged(
    entitlements: Entitlements, logs: Logs, code: str
) -> None:
    with tenant_scope(context(TENANT_B)), pytest.raises(FeatureNotInPlan) as caught:
        await entitlements.require(code)
    assert caught.value.detail == "This feature is not included in your hospital's plan."
    [event] = logs.events("entitlement_code_unknown")
    assert (event["level"], event["feature"], event["expected"]) == ("error", code[:64], "switch")
    assert event["tenant_id"] == str(TENANT_B)


async def test_an_unknown_limit_is_zero_and_logged(entitlements: Entitlements, logs: Logs) -> None:
    assert await limit(entitlements, "limit.facilities") == 0
    assert await limit(entitlements, VOICE, TENANT_B) == 0
    events = logs.events("entitlement_code_unknown")
    assert [(event["feature"], event["expected"]) for event in events] == [
        ("limit.facilities", "limit"),
        (VOICE, "limit"),
    ]


# --- tenants ---


async def test_a_check_without_a_tenant_context_fails_before_any_query(
    store: FakeStore, entitlements: Entitlements
) -> None:
    with pytest.raises(MissingTenantContext):
        await entitlements.require(VOICE)
    with pytest.raises(MissingTenantContext):
        await entitlements.limit(BRANCHES)
    assert store.loads == []


async def test_one_tenants_cached_entitlements_never_answer_for_another(
    store: FakeStore, entitlements: Entitlements
) -> None:
    for _ in range(2):  # the second round is answered from the cache
        assert not await allowed(entitlements, VOICE, TENANT_A)
        assert await allowed(entitlements, VOICE, TENANT_B)
        assert (await limit(entitlements), await limit(entitlements, tenant_id=TENANT_B)) == (3, 25)
    assert store.loads == [TENANT_A, TENANT_B]


async def test_tenants_checked_at_the_same_time_each_get_their_own_answer(
    store: FakeStore, entitlements: Entitlements
) -> None:
    store.gate = asyncio.Event()
    checks = [
        asyncio.create_task(allowed(entitlements, VOICE, tenant)) for tenant in (TENANT_A, TENANT_B) * 20
    ]
    await asyncio.sleep(0)
    store.gate.set()
    assert await asyncio.gather(*checks) == [False, True] * 20
    assert sorted(store.loads) == [TENANT_A, TENANT_B]


async def test_the_cache_keeps_the_most_recently_used_tenants_up_to_its_limit(
    store: FakeStore, clock: FakeClock
) -> None:
    entitlements = Entitlements(store, clock=clock, max_tenants=2)
    for tenant in (TENANT_A, TENANT_B, TENANT_A, TENANT_C):  # C pushes out B, used longest ago
        await allowed(entitlements, FAMILY, tenant)
    assert store.loads == [TENANT_A, TENANT_B, TENANT_C]
    await allowed(entitlements, FAMILY, TENANT_A)
    await allowed(entitlements, FAMILY, TENANT_B)
    assert store.loads == [TENANT_A, TENANT_B, TENANT_C, TENANT_B]


# --- freshness, one query at a time, cancellation ---


async def test_entitlements_are_read_again_after_60_seconds(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock
) -> None:
    """P2-S07-AC3, cache part: an add-on is selectable at the next refresh, within 60 s."""
    assert not await allowed(entitlements, LANGUAGES)
    store.held[TENANT_A] = snapshot(languages=grant("override"))
    clock.advance(59.9)
    assert not await allowed(entitlements, LANGUAGES)
    clock.advance(0.1)
    assert await allowed(entitlements, LANGUAGES)
    assert len(store.loads) == 2


async def test_the_60_seconds_count_from_the_start_of_the_query(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock
) -> None:
    store.gate = asyncio.Event()
    check = asyncio.create_task(allowed(entitlements, FAMILY))
    await store.started.wait()
    clock.advance(4)
    store.gate.set()
    assert await check
    clock.advance(56)
    assert await allowed(entitlements, FAMILY)
    assert len(store.loads) == 2


async def test_many_checks_on_a_cold_or_expired_cache_run_one_query(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock
) -> None:
    for expected in (1, 2):
        store.gate = asyncio.Event()
        checks = [asyncio.create_task(allowed(entitlements, FAMILY)) for _ in range(50)]
        await asyncio.sleep(0)
        store.gate.set()
        assert all(await asyncio.gather(*checks))
        assert len(store.loads) == expected
        clock.advance(60)


async def test_many_checks_while_the_database_is_down_make_one_attempt(
    store: FakeStore, entitlements: Entitlements
) -> None:
    store.gate, store.error = asyncio.Event(), ConnectionRefusedError(ERROR_TEXT)
    checks = [asyncio.create_task(allowed(entitlements, FAMILY)) for _ in range(50)]
    await asyncio.sleep(0)
    store.gate.set()
    assert not any(await asyncio.gather(*checks))
    assert len(store.loads) == 1


@pytest.mark.parametrize("cancelled", [0, 1])
async def test_cancelling_one_waiter_does_not_cancel_the_query_for_the_others(
    store: FakeStore, entitlements: Entitlements, cancelled: int
) -> None:
    store.gate = asyncio.Event()
    checks = [asyncio.create_task(allowed(entitlements, FAMILY)) for _ in range(3)]
    await store.started.wait()
    checks[cancelled].cancel()
    with pytest.raises(asyncio.CancelledError):
        await checks[cancelled]
    store.gate.set()
    assert await asyncio.gather(*(check for check in checks if not check.cancelled())) == [True, True]
    assert await allowed(entitlements, FAMILY)
    assert len(store.loads) == 1


async def test_a_query_whose_every_waiter_left_still_fills_the_cache(
    store: FakeStore, entitlements: Entitlements
) -> None:
    store.gate = asyncio.Event()
    check = asyncio.create_task(allowed(entitlements, FAMILY))
    await store.started.wait()
    check.cancel()
    with pytest.raises(asyncio.CancelledError):
        await check
    store.gate.set()
    assert await allowed(entitlements, FAMILY)
    assert len(store.loads) == 1


# --- invalidation: tenant.entitlements_changed ---


async def test_an_invalidated_tenant_is_read_again_at_once_and_only_that_tenant(
    store: FakeStore, entitlements: Entitlements
) -> None:
    await allowed(entitlements, LANGUAGES, TENANT_A)
    await allowed(entitlements, LANGUAGES, TENANT_B)
    store.held[TENANT_A] = snapshot(languages=grant("override"))
    entitlements.invalidate(TENANT_A)
    entitlements.invalidate(TENANT_C)  # never cached: nothing to drop
    assert await allowed(entitlements, LANGUAGES, TENANT_A)
    assert not await allowed(entitlements, LANGUAGES, TENANT_B)
    assert store.loads == [TENANT_A, TENANT_B, TENANT_A]


async def test_a_query_that_started_before_an_invalidation_never_fills_the_cache(
    store: FakeStore, entitlements: Entitlements
) -> None:
    store.held[TENANT_A] = snapshot(voice=grant())
    store.gate = slow = asyncio.Event()
    before = asyncio.create_task(allowed(entitlements, VOICE))
    await store.started.wait()
    store.held[TENANT_A] = snapshot(voice=grant("override", enabled=False))
    entitlements.invalidate(TENANT_A)
    store.gate = None
    assert not await allowed(entitlements, VOICE)  # its own query, not the one already running
    slow.set()
    assert await before  # began before the change
    assert not await allowed(entitlements, VOICE)
    assert len(store.loads) == 2


# --- P2-S07-AC5: the database is unreachable ---


async def test_a_failed_refresh_serves_the_last_answer_for_up_to_10_minutes_and_is_logged(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock, logs: Logs
) -> None:
    assert await allowed(entitlements, VOICE, TENANT_B)
    store.error = TimeoutError(ERROR_TEXT)
    clock.advance(60)
    assert await allowed(entitlements, VOICE, TENANT_B)
    assert await limit(entitlements, tenant_id=TENANT_B) == 25
    [event] = logs.events("entitlements_refresh_failed")
    assert (event["level"], event["error"], event["serving"]) == ("warning", "TimeoutError", "last_known")
    assert (event["age_seconds"], event["tenant_id"]) == (60, str(TENANT_B))
    clock.advance(540)
    assert await allowed(entitlements, VOICE, TENANT_B)  # exactly 10 minutes


async def test_ac5_after_10_minutes_paid_features_close_and_every_plan_features_stay_open(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock, logs: Logs
) -> None:
    assert await allowed(entitlements, VOICE, TENANT_B)
    store.error = ConnectionRefusedError(ERROR_TEXT)
    clock.advance(600.1)
    with tenant_scope(context(TENANT_B)), pytest.raises(FeatureNotInPlan) as caught:
        await entitlements.require(VOICE)
    assert caught.value.detail == (
        "We can't confirm right now that your hospital's plan includes AI voice receptionist. "
        "Please try again in a few minutes."
    )
    assert caught.value.extensions["confirmed"] is False  # the screen keeps its retry (E05-S06-AC1)
    assert await allowed(entitlements, FAMILY, TENANT_B)
    assert await limit(entitlements, tenant_id=TENANT_B) == 1  # what every plan allows, not B's 25
    [event] = logs.events("entitlements_refresh_failed")
    assert (event["level"], event["serving"]) == ("error", "every_plan_features")


async def test_an_outage_never_turns_on_what_an_override_turned_off(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock
) -> None:
    off = grant("override", enabled=False)
    store.held[TENANT_A] = snapshot(family=(grant(), off), branches=(grant(limit=3), off))
    assert not await allowed(entitlements, FAMILY)
    store.error = ConnectionRefusedError(ERROR_TEXT)
    clock.advance(601)
    assert not await allowed(entitlements, FAMILY)
    assert await limit(entitlements) == 0


@pytest.mark.parametrize("source", ["plan", "pilot"])
async def test_an_outage_opens_an_every_plan_feature_that_only_a_plan_or_pilot_row_has_off(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock, source: Source
) -> None:
    """Only an operator's decision outlives the 10 minutes; the rest falls back to what every plan has."""
    store.held[TENANT_A] = snapshot(family=grant(source, enabled=False))
    assert not await allowed(entitlements, FAMILY)
    store.error = ConnectionRefusedError(ERROR_TEXT)
    clock.advance(601)
    assert await allowed(entitlements, FAMILY)


async def test_an_outage_is_judged_by_the_newest_catalogue_this_process_read(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock
) -> None:
    assert await allowed(entitlements, FAMILY, TENANT_A)
    clock.advance(300)
    store.held[TENANT_B] = snapshot(CATALOGUE | {FAMILY: NO_LONGER_IN_EVERY_PLAN})
    await allowed(entitlements, FAMILY, TENANT_B)
    store.error = ConnectionRefusedError(ERROR_TEXT)
    clock.advance(301)
    assert not await allowed(entitlements, FAMILY, TENANT_A)


async def test_a_tenant_never_read_gets_the_every_plan_features_once_the_catalogue_is_known(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock
) -> None:
    await allowed(entitlements, FAMILY, TENANT_A)
    store.error = ConnectionRefusedError(ERROR_TEXT)
    clock.advance(3_600)
    assert await allowed(entitlements, FAMILY, TENANT_B)
    assert not await allowed(entitlements, VOICE, TENANT_B)
    assert await limit(entitlements, tenant_id=TENANT_B) == 1


async def test_a_process_that_never_reached_the_database_refuses_everything(
    store: FakeStore, entitlements: Entitlements, logs: Logs
) -> None:
    store.error = ConnectionRefusedError(ERROR_TEXT)
    assert not await allowed(entitlements, FAMILY)
    assert not await allowed(entitlements, VOICE)
    assert await limit(entitlements) == 0
    [event] = logs.events("entitlements_refresh_failed")
    assert (event["level"], event["serving"], event["age_seconds"]) == ("error", "nothing", None)


async def test_a_failure_is_not_retried_for_5_seconds_and_then_recovers(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock
) -> None:
    store.error = ConnectionRefusedError(ERROR_TEXT)
    assert not await allowed(entitlements, FAMILY)
    store.error = None
    clock.advance(4.9)
    assert not await allowed(entitlements, FAMILY)
    assert len(store.loads) == 1
    clock.advance(0.1)
    assert await allowed(entitlements, FAMILY)
    assert await allowed(entitlements, FAMILY)
    assert len(store.loads) == 2


async def test_a_database_that_never_answers_is_given_up_after_the_refresh_budget(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert await allowed(entitlements, VOICE, TENANT_B)
    clock.advance(60)
    monkeypatch.setattr(module, "REFRESH_TIMEOUT_SECONDS", 0.01)
    store.gate = asyncio.Event()  # never set
    async with asyncio.timeout(1):
        assert await allowed(entitlements, VOICE, TENANT_B)
    assert len(store.loads) == 2


async def test_a_programming_error_reaches_every_waiter_and_is_never_answered_from_the_cache(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock
) -> None:
    assert await allowed(entitlements, FAMILY)
    clock.advance(60)
    store.gate = asyncio.Event()
    store.error = ProgrammingError("select 1", None, RuntimeError('column "enabled" does not exist'))
    checks = [asyncio.create_task(allowed(entitlements, FAMILY)) for _ in range(3)]
    await asyncio.sleep(0)
    store.gate.set()
    assert [type(result) for result in await asyncio.gather(*checks, return_exceptions=True)] == [
        ProgrammingError
    ] * 3
    with pytest.raises(ProgrammingError):
        await allowed(entitlements, FAMILY)
    store.error = None
    assert await allowed(entitlements, FAMILY)
    assert len(store.loads) == 4


@pytest.mark.parametrize("waiters", [1, 3])
async def test_a_programming_error_nobody_waits_for_is_logged_once_without_its_text(
    store: FakeStore, entitlements: Entitlements, logs: Logs, waiters: int
) -> None:
    store.gate = asyncio.Event()
    store.error = ProgrammingError("select 1", None, RuntimeError(ERROR_TEXT))
    checks = [asyncio.create_task(allowed(entitlements, FAMILY)) for _ in range(waiters)]
    await store.started.wait()
    for check in checks:
        check.cancel()
    await asyncio.gather(*checks, return_exceptions=True)
    store.gate.set()
    for _ in range(5):
        await asyncio.sleep(0)
    [event] = logs.events("entitlements_refresh_broken")
    assert (event["level"], event["error"], event["tenant_id"]) == (
        "error",
        "ProgrammingError",
        str(TENANT_A),
    )


async def test_an_older_query_never_replaces_a_newer_catalogue(
    store: FakeStore, entitlements: Entitlements, clock: FakeClock
) -> None:
    """Family booking has just left one plan: a query from before that must not reopen it in an outage."""
    store.gate = slow = asyncio.Event()
    older = asyncio.create_task(allowed(entitlements, FAMILY, TENANT_A))
    await store.started.wait()
    clock.advance(1)
    store.gate = None
    store.held[TENANT_B] = snapshot(CATALOGUE | {FAMILY: NO_LONGER_IN_EVERY_PLAN})
    await allowed(entitlements, FAMILY, TENANT_B)
    slow.set()
    await older
    store.error = ConnectionRefusedError(ERROR_TEXT)
    assert not await allowed(entitlements, FAMILY, TENANT_C)
