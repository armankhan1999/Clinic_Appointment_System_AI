"""The patient API's edge: which host is served, and what everyone else is told (P8-S01-T02; P8-S01-AC1,
P8-S02-AC3; backend LLD 6.3, 7.4; security CTL-75).

The database behind it is in tests/integration/test_patient_api.py; here its two ports are in memory.
"""

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import ClientDisconnect
from starlette.routing import Mount

from clinic.api.app import SECURITY_HEADERS, create_app
from clinic.api.patient_app import PATIENT_API_PATH
from clinic.platform.app.patient_site import PatientSites
from clinic.platform.domain.patient_site import HostedTenant, PublicProfile
from clinic.shared.observability import configure_logging
from clinic.shared.tenancy import TenantContext, current_tenant

from .messaging_doubles import TENANT_A
from .test_config import make_settings
from .test_request_route_table import PATIENT_PATHS

HOST = "book.sunrise.example"
TENANT = "/api/patient/v1/tenant"
SUNRISE = HostedTenant(
    tenant_id=TENANT_A, domain_kind="patient_web", status="active", db_route="pooled", default_locale="hi"
)
PROFILE = PublicProfile(
    name="Sunrise Hospitals",
    phone="+91 22 5550 0100",
    address="1 Hill Road, Mumbai",
    front_desk_hours="Mon to Sat, 8 am to 8 pm",
    timezone="Asia/Kolkata",
)


class Hosts:
    """`HostedTenants` in memory; remembers what it was asked."""

    def __init__(self, found: HostedTenant | None = None, error: Exception | None = None) -> None:
        self.found, self.error = found, error
        self.asked: list[str] = []

    async def find(self, host: str) -> HostedTenant | None:
        self.asked.append(host)
        if self.error is not None:
            raise self.error
        return self.found if host == HOST else None


class Profiles:
    def __init__(self, profile: PublicProfile | None = PROFILE) -> None:
        self.profile = profile
        self.contexts: list[TenantContext] = []

    async def load(self, ctx: TenantContext) -> PublicProfile | None:
        assert current_tenant() is ctx
        self.contexts.append(ctx)
        return self.profile


def no_database() -> AsyncSession:
    raise AssertionError("this test must not open a database session")


def patient_app(app: FastAPI) -> FastAPI:
    [mount] = [route for route in app.routes if isinstance(route, Mount) and route.path == PATIENT_API_PATH]
    return cast(FastAPI, mount.app)


def full_app(
    hosts: Hosts | None = None,
    profiles: Profiles | None = None,
    sessions: Callable[[], AsyncSession] = no_database,
) -> FastAPI:
    """The real app of the api process; `hosts` and `profiles` replace the patient API's two SQL adapters."""
    app = create_app(make_settings(), session_factory=cast(async_sessionmaker[AsyncSession], sessions))
    if hosts is not None:
        patient = patient_app(app)
        sites = PatientSites(hosts, profiles or Profiles())
        patient.state.services = replace(patient.state.services, sites=sites)
    return app


async def get(app: FastAPI, path: str = TENANT, method: str = "GET", **options: Any) -> httpx.Response:
    headers = options.pop("headers", {"Host": HOST})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        return await client.request(method, path, headers=headers, **options)


async def asgi(app: FastAPI, headers: list[tuple[bytes, bytes]], path: str = TENANT) -> tuple[int, bytes]:
    """One GET with exactly these headers: httpx always sends one Host."""
    sent: list[Any] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Any) -> None:
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
        "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "headers": headers,
        "client": ("203.0.113.9", 5000), "server": ("127.0.0.1", 8000),
    }  # fmt: skip
    await app(scope, receive, send)
    body = b"".join(message.get("body", b"") for message in sent)
    return sent[0]["status"], body


def events(captured: str, name: str) -> list[dict[str, Any]]:
    lines = [json.loads(line) for line in captured.splitlines() if line.startswith("{")]
    return [line for line in lines if line["event"] == name]


# --- the host decides the tenant ---


async def test_ac1_a_patient_host_gets_its_hospitals_public_details_and_nothing_else() -> None:
    hosts, profiles = Hosts(SUNRISE), Profiles()
    response = await get(full_app(hosts, profiles))
    assert (response.status_code, response.headers["content-type"]) == (200, "application/json")
    assert response.json() == {
        "name": "Sunrise Hospitals",
        "phone": "+91 22 5550 0100",
        "address": "1 Hill Road, Mumbai",
        "front_desk_hours": "Mon to Sat, 8 am to 8 pm",
        "timezone": "Asia/Kolkata",
        "default_locale": "hi",
    }
    assert hosts.asked == [HOST]
    [ctx] = profiles.contexts
    assert (ctx.tenant_id, ctx.source, ctx.actor.label, ctx.locale, ctx.db_route) == (
        TENANT_A, "patient", "system:patient-api", "hi", "pooled",
    )  # fmt: skip
    assert ctx.request_id == response.headers["X-Request-ID"]


@pytest.mark.parametrize("header", ["Book.Sunrise.EXAMPLE", f"{HOST}:443", f"{HOST}:3000"])
async def test_a_host_is_matched_in_any_case_and_without_its_port(header: str) -> None:
    hosts = Hosts(SUNRISE)
    assert (await get(full_app(hosts), headers={"Host": header})).status_code == 200
    assert hosts.asked == [HOST]


@pytest.mark.parametrize(
    "header",
    [
        "",
        "abc",  # shorter than any registered host
        "a" * 254,
        "book.sunrise.example/..",
        "book.sunrise.example:",
        "book.sunrise.example:port",
        "book.sunrise.example:123456",
        "user@book.sunrise.example",
        "book.sunrise.example, evil.example",
        "book sunrise example",
        "book_sunrise.example",
        "[2001:db8::1]",
        "book.sunrise.example%00",
        "b\xf6ok.sunrise.example",
    ],
)
async def test_a_host_that_cannot_be_registered_is_refused_without_a_query(header: str) -> None:
    hosts = Hosts(SUNRISE)
    status, _ = await asgi(full_app(hosts), [(b"host", header.encode("latin-1"))])
    assert (status, hosts.asked) == (404, [])


@pytest.mark.parametrize("count", [0, 2])
async def test_exactly_one_host_header_is_needed(count: int) -> None:
    hosts = Hosts(SUNRISE)
    status, _ = await asgi(full_app(hosts), [(b"host", HOST.encode())] * count)
    assert (status, hosts.asked) == (404, [])


async def test_nothing_else_the_caller_sends_names_a_tenant() -> None:
    """X-Forwarded-Host and friends are never read, from a trusted proxy or not."""
    claims = {
        "X-Forwarded-Host": HOST,
        "Forwarded": f"host={HOST}",
        "X-Original-Host": HOST,
        "X-Tenant-ID": str(TENANT_A),
        "Origin": f"https://{HOST}",
        "Referer": f"https://{HOST}/",
        "Cookie": f"tenant_id={TENANT_A}",
    }
    hosts = Hosts(SUNRISE)
    response = await get(full_app(hosts), headers={"Host": "evil.example", **claims})
    assert (response.status_code, hosts.asked) == (404, ["evil.example"])
    in_query = await get(full_app(Hosts(SUNRISE)), params={"tenant_id": str(TENANT_A)})
    assert (in_query.status_code, in_query.json()["errors"]) == (
        422, [{"pointer": "/tenant_id", "code": "unknown_field", "message": "Unknown field."}],
    )  # fmt: skip


# --- everyone who is refused sees one answer (P8-S02-AC3) ---

REFUSED = [
    (None, "unknown_host"),
    (replace(SUNRISE, domain_kind="staff_web"), "not_a_patient_host"),
    (replace(SUNRISE, domain_kind="widget_origin"), "not_a_patient_host"),
    *[
        (replace(SUNRISE, status=status), "tenant_not_active")
        for status in ("onboarding", "suspended", "offboarding", "closed", "a-status-added-later")
    ],
]


async def test_ac3_every_refused_host_gets_the_same_answer_and_its_reason_is_only_logged(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    answers = []
    for found, _ in REFUSED:
        profiles = Profiles()
        response = await get(
            full_app(Hosts(found), profiles), headers={"Host": HOST, "X-Request-ID": "same-id-1"}
        )
        assert profiles.contexts == [], "no tenant data is read"
        answers.append((response.status_code, sorted(response.headers.items()), response.content))
    malformed = await get(full_app(Hosts(None)), headers={"Host": "evil_host", "X-Request-ID": "same-id-1"})
    answers.append((malformed.status_code, sorted(malformed.headers.items()), malformed.content))
    assert answers == answers[:1] * len(answers)
    status, _, content = answers[0]
    assert (status, json.loads(content)) == (
        404,
        {
            "type": "urn:slotsense:problem:not-found",
            "title": "Not found",
            "status": 404,
            "instance": TENANT,
            "code": "NOT_FOUND",
            "request_id": "same-id-1",
            "retryable": False,
        },
    )
    refusals = events(capsys.readouterr().out, "patient_host_refused")
    expected = [(reason, HOST) for _, reason in REFUSED] + [("malformed_host", None)]
    assert [(line["reason"], line.get("host")) for line in refusals] == expected
    assert all("tenant_id" not in line for line in refusals)


async def test_a_suspended_host_cannot_be_told_from_an_unknown_one_by_a_bad_request() -> None:
    suspended = Hosts(replace(SUNRISE, status="suspended"))
    for hosts in (Hosts(None), suspended):
        assert (await get(full_app(hosts), params={"nope": "1"})).status_code == 404


# --- failures ---


async def test_an_unreachable_database_is_a_503_for_every_host_and_never_another_tenant(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")

    def refused() -> AsyncSession:
        raise ConnectionRefusedError(10061, "connect to db.internal.example:6543 as clinic_app failed")

    app = full_app(sessions=refused)  # the real SQL adapters
    for host in (HOST, "evil.example"):
        response = await get(app, headers={"Host": host})
        body = response.json()
        assert (response.status_code, response.headers["content-type"]) == (503, "application/problem+json")
        assert (body["code"], body["retryable"]) == ("SERVICE_UNAVAILABLE", True)
        assert set(body) == {
            "type", "title", "status", "detail", "instance", "code", "request_id", "retryable",
        }  # fmt: skip
        assert "db.internal" not in response.text
    out = capsys.readouterr().out
    errors = events(out, "http_unhandled_error")
    assert [line["error"] for line in errors] == ["ConnectionRefusedError"] * 2
    assert "db.internal" not in out


async def test_a_lookup_that_does_not_answer_is_given_up(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from clinic.platform.app import patient_site

    class Stuck(Hosts):
        async def find(self, host: str) -> HostedTenant | None:
            await asyncio.Event().wait()
            return None

    monkeypatch.setattr(patient_site, "DATABASE_TIMEOUT_SECONDS", 0.01)
    assert (await get(full_app(Stuck()))).status_code == 503


async def test_a_defect_is_a_generic_500_problem(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    response = await get(full_app(Hosts(error=ValueError("patient Asha, +91 98765 43210"))))
    assert (response.status_code, response.json()["code"]) == (500, "INTERNAL")
    out = capsys.readouterr().out
    assert "Asha" not in response.text + out
    [line] = events(out, "http_unhandled_error")
    assert (line["error"], line["path"]) == ("ValueError", TENANT)


async def test_a_tenant_without_its_settings_is_an_error_not_a_blank_or_another_hospital(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    response = await get(full_app(Hosts(SUNRISE), Profiles(None)))
    assert (response.status_code, response.json()["code"]) == (500, "INTERNAL")
    [line] = events(capsys.readouterr().out, "http_unhandled_error")
    assert (line["error"], line["tenant_id"]) == ("PublicProfileMissingError", str(TENANT_A))


async def test_a_dedicated_tenant_without_an_engine_is_not_served_from_the_shared_database() -> None:
    from clinic.platform.infra.patient_site import SqlPublicProfiles

    def opened() -> AsyncSession:
        raise AssertionError("a session on the shared database was opened")

    profiles = SqlPublicProfiles(cast(async_sessionmaker[AsyncSession], opened))
    hosts = Hosts(replace(SUNRISE, db_route="0193f6c2-7b1e-7c4a-9d0e-2f5a1c3b8e47"))
    response = await get(full_app(hosts, cast(Profiles, profiles)))
    assert (response.status_code, response.json()["code"]) == (500, "INTERNAL")


# --- the family's own conventions ---


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [
        ("GET", "/api/patient/v1/nope", 404, "NOT_FOUND"),
        ("GET", "/api/patient/v1/tenant/", 404, "NOT_FOUND"),  # no redirect built from the Host header
        ("POST", TENANT, 405, "METHOD_NOT_ALLOWED"),
        ("GET", "/api/patient/v1/csp-reports", 405, "METHOD_NOT_ALLOWED"),
    ],
)
async def test_every_error_is_problem_json(method: str, path: str, status: int, code: str) -> None:
    response = await get(full_app(Hosts(SUNRISE)), path, method)
    assert (response.status_code, response.headers["content-type"]) == (status, "application/problem+json")
    body = response.json()
    assert (body["code"], body["instance"]) == (code, path)
    assert "error" not in body, "the Phase 1 envelope stays with the Phase 1 endpoints"
    if status == 405:
        assert response.headers["allow"] == ("GET" if method == "POST" else "POST")


async def test_phase1_errors_keep_their_envelope() -> None:
    response = await get(full_app(), "/api/v1/nope")
    assert (response.status_code, response.headers["content-type"]) == (404, "application/json")
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_no_answer_may_be_stored_by_a_shared_cache() -> None:
    for hosts in (Hosts(SUNRISE), Hosts(None), Hosts(error=OSError()), Hosts(error=ValueError())):
        response = await get(full_app(hosts))
        assert {name: response.headers[name] for name in SECURITY_HEADERS} == SECURITY_HEADERS
        assert response.headers["cache-control"] == "no-store"
        assert "set-cookie" not in response.headers
        assert "access-control-allow-origin" not in response.headers


async def test_the_access_log_names_the_tenant_once_it_is_known(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    await get(full_app(Hosts(SUNRISE)))
    await get(full_app(Hosts(None)))
    served, refused = events(capsys.readouterr().out, "http_request")
    assert (served["path"], served["status"], served["tenant_id"]) == (TENANT, 200, str(TENANT_A))
    assert (refused["status"], "tenant_id" in refused) == (404, False)


async def test_the_api_description_is_served_in_development_only() -> None:
    path = "/api/patient/v1/openapi.json"
    development = create_app(make_settings(env="development"))
    described = (await get(development, path)).json()
    assert set(described["paths"]) == PATIENT_PATHS | {"/csp-reports"}
    assert (await get(full_app(), path)).status_code == 404


async def test_a_client_that_leaves_is_not_an_unhandled_error(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    await get(full_app(Hosts(error=ClientDisconnect())))
    assert events(capsys.readouterr().out, "http_unhandled_error") == []
