"""P2-S02-AC5 / NFR-OBS-1 (P2-S02-T06): every log line and span of a request carries tenant_id and
request_id."""

import asyncio
import json
from collections.abc import Mapping
from uuid import UUID

import httpx
import pytest
import structlog
from opentelemetry import trace
from opentelemetry.util.types import AnyValue

import clinic.observability as compat
from clinic.api.app import create_app
from clinic.shared import observability
from clinic.shared.observability import bind_request_id, configure_logging
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

from .test_config import make_settings

TENANT_A = UUID("00000000-0000-7000-8000-00000000000a")
TENANT_B = UUID("00000000-0000-7000-8000-00000000000b")


def context(tenant_id: UUID = TENANT_A, request_id: str = "req-12345678") -> TenantContext:
    return TenantContext(
        tenant_id=tenant_id,
        actor=Actor(kind="staff", audit_id="0193f6c2-7d1e-7000-8000-000000000001"),
        source="staff",
        request_id=request_id,
    )


def log_events(captured: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in captured.splitlines() if line.strip().startswith("{")]


class RecordingSpan(trace.NonRecordingSpan):
    """Test double for an SDK span (only opentelemetry-api is installed): records its attributes."""

    def __init__(self) -> None:
        super().__init__(trace.SpanContext(trace_id=0x1F, span_id=0x2F, is_remote=False))
        self.attributes: dict[str, AnyValue] = {}

    def is_recording(self) -> bool:
        return True

    def set_attribute(self, key: str, value: AnyValue) -> None:
        self.attributes[key] = value

    def set_attributes(self, attributes: Mapping[str, AnyValue]) -> None:
        self.attributes.update(attributes)


def test_log_lines_inside_a_tenant_scope_carry_tenant_id_and_request_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    log = structlog.get_logger("test")
    with bind_request_id("req-12345678"), tenant_scope(context()):
        log.info("slot_search", doctors=3)
    log.info("outside")
    inside, outside = log_events(capsys.readouterr().out)
    assert (inside["tenant_id"], inside["request_id"]) == (str(TENANT_A), "req-12345678")
    assert "tenant_id" not in outside
    assert "request_id" not in outside


async def test_request_lines_logged_after_the_tenant_scope_still_carry_the_tenant(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The HTTP middleware logs after the route ran in another task (Starlette's call_next), so the
    tenant bound inside the route must reach the request's own access-log line."""
    configure_logging("INFO")
    log = structlog.get_logger("test")

    async def route() -> None:
        with tenant_scope(context()):
            log.info("in_route")

    with bind_request_id("req-12345678"):
        await asyncio.create_task(route())
        log.info("http_request")
    in_route, access = log_events(capsys.readouterr().out)
    for event in (in_route, access):
        assert (event["tenant_id"], event["request_id"]) == (str(TENANT_A), "req-12345678")


def test_a_request_keeps_the_first_tenant_it_ran_as(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    log = structlog.get_logger("test")
    with bind_request_id("req-12345678"):
        with tenant_scope(context(TENANT_A)):
            pass
        with tenant_scope(context(TENANT_B)):
            log.info("inner")
        log.info("after")
    inner, after = log_events(capsys.readouterr().out)
    assert inner["tenant_id"] == str(TENANT_B)
    assert after["tenant_id"] == str(TENANT_A)


def test_tenant_does_not_leak_into_the_next_request(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    log = structlog.get_logger("test")
    with bind_request_id("req-aaaaaaaa"), tenant_scope(context()):
        pass
    with bind_request_id("req-bbbbbbbb"):
        log.info("next_request")
    [event] = log_events(capsys.readouterr().out)
    assert event["request_id"] == "req-bbbbbbbb"
    assert "tenant_id" not in event


def test_tenant_scope_sets_tenant_id_and_request_id_on_the_current_span() -> None:
    span = RecordingSpan()
    with trace.use_span(span), bind_request_id("req-12345678"), tenant_scope(context()):
        pass
    assert span.attributes == {"request_id": "req-12345678", "tenant_id": str(TENANT_A)}


def test_bind_request_id_sets_request_id_on_the_current_span() -> None:
    span = RecordingSpan()
    with trace.use_span(span), bind_request_id("req-12345678"):
        pass
    assert span.attributes == {"request_id": "req-12345678"}


def test_no_current_span_is_a_no_op() -> None:
    assert not trace.get_current_span().is_recording()
    with bind_request_id("req-12345678"), tenant_scope(context()):
        pass


async def test_every_log_line_of_an_api_request_carries_tenant_id_and_request_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def ready() -> bool:
        return True

    app = create_app(make_settings(), readiness=ready)

    @app.get("/probe/tenant")
    async def probe() -> dict[str, str]:
        # Stands in for the session-derived tenant dependency (P2-S02-T04).
        with tenant_scope(context(request_id="req-api-00001")):
            structlog.get_logger("test").info("route_work")
        return {"status": "ok"}

    configure_logging("INFO")
    capsys.readouterr()  # drop start-up lines (db_tls_unverified): only the request's lines count here
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        response = await c.get("/probe/tenant", headers={"X-Request-ID": "req-api-00001"})
    assert response.status_code == 200
    events = log_events(capsys.readouterr().out)
    assert {e["event"] for e in events} == {"route_work", "http_request"}
    for event in events:
        assert (event["tenant_id"], event["request_id"]) == (str(TENANT_A), "req-api-00001"), event


def test_the_old_module_path_still_serves_the_same_objects() -> None:
    for name in compat.__all__:
        assert getattr(compat, name) is getattr(observability, name), name
    assert set(compat.__all__) >= {
        "bind_request_id",
        "configure_logging",
        "new_request_id",
        "request_id_var",
        "safe_exception_fields",
    }
