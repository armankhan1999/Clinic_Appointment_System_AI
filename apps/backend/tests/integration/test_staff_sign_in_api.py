"""Staff sign-in, the tenant of a request and the tenant switch through the real API and database (P3-S01,
P3-S02-AC2, P2-S02-AC1, P2-S02-AC4). One person, Asha, works at two hospitals.
"""

import hashlib
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from clinic.api import routes_staff
from clinic.api.deps import SESSION_COOKIE
from clinic.channels.api import staff as channels_staff
from clinic.config import Settings
from clinic.shared.api.endpoint import spec_of
from clinic.shared.mail import Mail, MailUnavailableError
from clinic.shared.passwords import hash_password

from .api_harness import api_client
from .conftest import seed_platform
from .test_patient_api import ORGANISATION
from .test_platform_identity import LINK, SET_PASSWORD
from .test_platform_schema import add_cluster, add_tenant, on_schema
from .test_tenant_foundation import schema_tx

EMAIL, PASSWORD = "asha@sunrise.example", "a long enough password"
LOGIN, VERIFY, ME = "/api/v1/auth/login", "/api/v1/auth/login/verify", "/api/v1/auth/me"
SWITCH = "/api/v1/auth/session/tenant"
ADD_STAFF = text(
    "insert into staff_users (id, tenant_id, username, display_name, password_hash, role, active) "
    "values (:id, :tenant, :username, 'Asha Rao', 'unused', :role, :active)"
)
ADD_DOCTOR = text(
    "insert into doctors (id, tenant_id, name, specialty) values (:id, :tenant, :name, 'Cardiology')"
)


MEERA = "meera@sunrise.example"


@dataclass
class Outbox:
    """Stands where the mail server is."""

    mails: list[Mail] = field(default_factory=list)
    down: bool = False

    async def send(self, mail: Mail) -> None:
        if self.down:
            raise MailUnavailableError("down")
        self.mails.append(mail)

    def code(self) -> str:
        found = re.search(r"\b[0-9]{6}\b", self.mails[-1].text)
        assert found is not None
        return found.group()


@dataclass
class World:
    client: httpx.AsyncClient
    mail: Outbox
    owner: AsyncEngine
    tenants: AsyncEngine
    settings: Settings
    north: uuid.UUID
    south: uuid.UUID
    elsewhere: uuid.UUID
    staff: dict[uuid.UUID, uuid.UUID]

    async def begin(self, client: httpx.AsyncClient, email: str = EMAIL) -> dict[str, str]:
        """The password step; answers what the code step sends."""
        started = await client.post(LOGIN, json={"email": email, "password": PASSWORD})
        assert started.status_code == 200, started.text
        return {"attempt_id": started.json()["attempt_id"], "code": self.mail.code()}

    async def sign_in(self, client: httpx.AsyncClient | None = None, email: str = EMAIL) -> dict[str, Any]:
        client = client or self.client
        answer = await client.post(VERIFY, json=await self.begin(client, email))
        assert answer.status_code == 200, answer.text
        client.headers["X-CSRF-Token"] = answer.json()["csrf_token"]
        body: dict[str, Any] = answer.json()
        return body

    async def add_person(self, tenant: uuid.UUID, username: str, email: str, role: str) -> uuid.UUID:
        user = uuid.uuid7()
        staff = {"id": user, "tenant": tenant, "username": username, "role": role, "active": True}
        async with schema_tx(self.tenants, self.settings.db_test_schema, tenant) as conn:
            await conn.execute(ADD_STAFF, staff)
        async with schema_tx(self.owner, self.settings.db_test_platform_schema, tenant) as conn:
            await conn.execute(LINK, {"user": user, "email": email})
            await conn.execute(SET_PASSWORD, {"user": user, "hash": await hash_password(PASSWORD)})
        return user

    async def platform(self, sql: str, **params: object) -> list[Any]:
        async with on_schema(self.owner, self.settings.db_test_platform_schema, autocommit=True) as conn:
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []

    async def switch_off(self, tenant: uuid.UUID) -> None:
        async with schema_tx(self.tenants, self.settings.db_test_schema, tenant) as conn:
            await conn.execute(
                text("update staff_users set active = false where id = :id"), {"id": self.staff[tenant]}
            )

    async def audit(self, tenant: uuid.UUID) -> list[str]:
        """What the person did as a member of this hospital, in order."""
        async with schema_tx(self.tenants, self.settings.db_test_schema, tenant) as conn:
            rows = await conn.execute(
                text("select action from audit_log where actor_id = :actor order by ts, id"),
                {"actor": str(self.staff[tenant])},
            )
            return list(rows.scalars())


@pytest.fixture
async def world(
    settings: Settings,
    platform_engine: AsyncEngine,
    migrator_engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    clean_platform: None,
) -> AsyncIterator[World]:
    await seed_platform(platform_engine, settings)
    async with on_schema(platform_engine, settings.db_test_platform_schema) as conn:
        cluster = await add_cluster(conn)
        north, south, elsewhere = [
            await add_tenant(conn, cluster, slug, status="active") for slug in ("north", "south", "elsewhere")
        ]
        await conn.execute(text("update tenants set display_name = initcap(slug) || ' Hospital'"))
        await conn.commit()
    staff = {north: uuid.uuid7(), south: uuid.uuid7()}
    password_hash = await hash_password(PASSWORD)
    for tenant, user in staff.items():
        async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as conn:
            await conn.execute(ORGANISATION, {"tenant": tenant})
            role = "admin" if tenant == north else "receptionist"
            await conn.execute(
                ADD_STAFF, {"id": user, "tenant": tenant, "username": "asha", "role": role, "active": True}
            )
            await conn.execute(ADD_DOCTOR, {"id": uuid.uuid7(), "tenant": tenant, "name": f"Dr {role}"})
        async with schema_tx(platform_engine, settings.db_test_platform_schema, tenant) as conn:
            await conn.execute(LINK, {"user": user, "email": EMAIL})
            await conn.execute(SET_PASSWORD, {"user": user, "hash": password_hash})
    mail = Outbox()
    async with api_client(settings, session_factory, mail=mail) as client:
        client.headers["User-Agent"] = "pytest-browser"
        yield World(client, mail, platform_engine, migrator_engine, settings, north, south, elsewhere, staff)


async def test_a_password_and_a_code_open_one_session_and_the_code_is_then_dead(world: World) -> None:
    """P3-S01-AC1, AC2, AC4; a cookie planted before the sign-in is not adopted (session fixation)."""
    client = world.client
    planted = "s2.planted-by-an-attacker"
    client.cookies.set(SESSION_COOKIE, planted, domain="testserver.local")
    started = await client.post(LOGIN, json={"email": " Asha@Sunrise.Example", "password": PASSWORD})
    assert started.status_code == 200
    assert set(started.json()) == {"attempt_id", "expires_in_seconds", "resend_in_seconds"}
    assert "set-cookie" not in started.headers  # a password alone opens nothing
    assert world.mail.mails[-1].to == EMAIL
    finish = {"attempt_id": started.json()["attempt_id"], "code": world.mail.code()}
    client.cookies.clear()
    done = await client.post(VERIFY, json=finish)
    assert done.status_code == 200
    cookie = done.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "samesite=lax" in cookie.lower()
    token = client.cookies[SESSION_COOKIE]
    assert token != planted
    [session] = await world.platform("select * from staff_sessions")
    assert session.token_hash == hashlib.sha256(token.encode()).digest()
    assert (session.auth_method, session.tenant_id, session.user_agent) == (
        "password_otp",
        world.north,
        "pytest-browser",
    )
    body = done.json()
    assert body["tenant"] == {"id": str(world.north), "name": "North Hospital"}
    assert {each["id"] for each in body["tenants"]} == {str(world.north), str(world.south)}
    assert "settings.write" in body["permissions"]
    assert body["scopes"] == [{"role": "branch_admin", "branch_id": None, "department_id": None}]
    assert set(body["features"].values()) <= {"on", "not_in_plan", "off_by_admin"}  # P2-S07-AC2
    assert (await client.get(ME)).json() == body

    refused = await client.post("/api/v1/auth/logout")  # no CSRF token
    assert (refused.status_code, refused.json()["error"]["details"]) == (403, {"reason": "csrf"})
    with capture_logs() as logs:
        replay = await client.post(VERIFY, json=finish)
    assert (replay.status_code, replay.json()["code"]) == (400, "LOGIN_STATE_INVALID")
    [event] = [line for line in logs if line["event"] == "login.callback_rejected"]
    assert (event["client_ip"], event["user_agent"]) == ("127.0.0.1", "pytest-browser")
    assert (await client.get(ME)).status_code == 200

    out = await client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": body["csrf_token"]})
    assert out.status_code == 204
    client.cookies.set(SESSION_COOKIE, token, domain="testserver.local")
    ended = await client.get(ME)
    assert (ended.status_code, ended.json()["error"]["details"]) == (401, {"reason": "session_ended"})
    assert "Max-Age=0" in ended.headers["set-cookie"]  # P3-S01-AC3: the browser drops it
    # The first code also makes email the second factor of an account that had none (P3-S02).
    assert await world.audit(world.north) == ["auth.mfa_enrolled", "auth.signed_in", "auth.signed_out"]


async def test_an_unknown_email_and_a_wrong_password_look_the_same_up_to_the_lock(world: World) -> None:
    """Enumeration and P3-S02-AC2: same status, same body, same lock after five failures."""
    stories: list[list[tuple[int, Any]]] = []
    with capture_logs() as logs:
        for email in (EMAIL, "nobody@sunrise.example"):
            answers = []
            for _ in range(6):
                response = await world.client.post(LOGIN, json={"email": email, "password": "not it at all"})
                body = response.json()
                answers.append((response.status_code, {k: body[k] for k in ("code", "detail", "title")}))
                # Past the ten requests a minute of one address, which is not what this test is about.
                world.client.headers["X-Forwarded-For"] = f"203.0.113.{len(stories) * 10 + len(answers)}"
            stories.append(answers)
    assert stories[0] == stories[1]
    assert [status for status, _ in stories[0]] == [401] * 5 + [423]
    assert [line["event"] for line in logs if "locked" in line["event"]] == ["auth.sign_in_locked"] * 2
    assert "sunrise" not in str(logs)
    assert world.mail.mails == []
    right = await world.client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
    assert (right.status_code, right.json()["code"]) == (423, "ACCOUNT_LOCKED")


async def test_wrong_codes_count_down_and_lock(world: World) -> None:
    started = await world.client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
    wrong = {"attempt_id": started.json()["attempt_id"], "code": "000000"}
    if world.mail.code() == "000000":  # one in a million
        wrong["code"] = "000001"
    answers = [await world.client.post(VERIFY, json=wrong) for _ in range(5)]
    assert [each.json()["code"] for each in answers] == ["OTP_INVALID"] * 4 + ["ACCOUNT_LOCKED"]
    assert [each.json().get("attempts_left") for each in answers] == [4, 3, 2, 1, None]
    right = await world.client.post(VERIFY, json=wrong | {"code": world.mail.code()})
    assert right.status_code == 423
    assert await world.platform("select 1 from staff_sessions") == []


async def test_a_mail_server_that_is_down_stops_sign_in_but_no_open_session(world: World) -> None:
    """P3-S01-AC5."""
    await world.sign_in()
    world.mail.down = True
    other = await world.client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
    assert (other.status_code, other.json()["code"]) == (503, "PROVIDER_UNAVAILABLE")
    assert other.json()["detail"].startswith("Sign-in is unavailable right now; please try again in a few")
    assert (await world.client.get(ME)).status_code == 200


async def test_both_session_limits_end_a_session(world: World) -> None:
    """P3-S01-AC3: 60 minutes idle, 12 hours absolute."""
    aged = "update staff_sessions set created_at = now() - interval '2 hours', "
    for passed in (
        aged + "expires_at = now() + interval '10 hours', last_seen_at = now() - interval '61 minutes' "
        "where revoked_at is null",
        aged + "expires_at = now() - interval '1 second', last_seen_at = now() - interval '2 seconds' "
        "where revoked_at is null",
    ):
        await world.sign_in()
        await world.platform(passed)
        ended = await world.client.get(ME)
        assert ended.status_code == 401
        assert "Max-Age=0" in ended.headers["set-cookie"]
        world.client.cookies.clear()


async def test_an_event_stream_the_browser_reopens_never_keeps_a_session_alive(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P3-S01-AC3: an EventSource cannot send X-Background-Refresh, so the route itself says it is not
    activity; reconnecting to it all day leaves the 60-minute idle limit where it was."""
    monkeypatch.setattr(routes_staff, "EVENT_STREAM_S", 0.0)  # each connection ends at once, as after a drop
    await world.sign_in()
    await world.platform(
        "update staff_sessions set last_seen_at = now() - interval '50 minutes' where revoked_at is null"
    )
    last_seen = "select last_seen_at from staff_sessions where revoked_at is null"
    [(idle_since,)] = await world.platform(last_seen)
    for _ in range(3):
        opened = await world.client.get("/api/v1/attention/events", headers={"Accept": "text/event-stream"})
        assert opened.status_code == 200
        assert opened.headers["content-type"].startswith("text/event-stream")
    assert await world.platform(last_seen) == [(idle_since,)]
    assert (await world.client.get(ME)).status_code == 200  # a request a person makes does count
    [(touched,)] = await world.platform(last_seen)
    assert touched > idle_since
    await world.platform(
        "update staff_sessions set last_seen_at = now() - interval '61 minutes' where revoked_at is null"
    )
    ended = await world.client.get("/api/v1/attention/events", headers={"Accept": "text/event-stream"})
    assert ended.status_code == 401
    inbox = spec_of(channels_staff.stream_events)  # the inbox stream is declared the same way
    assert inbox is not None
    assert inbox.activity is False


async def test_no_request_names_its_own_tenant(world: World) -> None:
    """P2-S02-AC1: the header is ignored and reported; a body field is refused and reported."""
    await world.sign_in()
    with capture_logs() as logs:
        doctors = await world.client.get("/api/v1/doctors", headers={"X-Tenant-Id": str(world.south)})
        body = await world.client.patch(
            "/api/v1/settings", json={"clinic_name": "Taken over", "tenant_id": str(world.south)}
        )
    assert [each["name"] for each in doctors.json()["items"]] == ["Dr admin"]
    assert body.status_code == 422
    reported = [line for line in logs if line["event"] == "tenant_override_attempt"]
    assert [line["route"] for line in reported] == ["/doctors", "/settings"]
    assert [line["client_ip"] for line in reported] == ["127.0.0.1"] * 2


async def test_switching_the_hospital_gives_a_new_session_and_ends_the_old_one(world: World) -> None:
    """P2-S02-AC4."""
    before = await world.sign_in()
    old = world.client.cookies[SESSION_COOKIE]
    for stranger in (world.elsewhere, world.north, uuid.uuid7()):  # not theirs, already here, unknown
        refused = await world.client.post(SWITCH, json={"tenant_id": str(stranger)})
        assert (refused.status_code, refused.json()["code"]) == (404, "NOT_FOUND")
    moved = await world.client.post(SWITCH, json={"tenant_id": str(world.south)})
    assert moved.status_code == 200, moved.text
    after = moved.json()
    assert (after["tenant"]["name"], after["user"]["role"]) == ("South Hospital", "receptionist")
    assert after["csrf_token"] != before["csrf_token"]
    assert "settings.write" not in after["permissions"]
    doctors = await world.client.get("/api/v1/doctors")
    assert [each["name"] for each in doctors.json()["items"]] == ["Dr receptionist"]
    world.client.cookies.clear()
    world.client.cookies.set(SESSION_COOKIE, old, domain="testserver.local")
    assert (await world.client.get(ME)).status_code == 401
    assert await world.audit(world.south) == ["session.tenant_switched"]
    ends = await world.platform("select count(distinct expires_at) from staff_sessions")
    assert ends[0][0] == 1


async def test_an_account_that_is_switched_off_gets_no_session(world: World) -> None:
    await world.switch_off(world.north)
    assert (await world.sign_in())["tenant"]["id"] == str(world.south)  # the other hospital still works
    await world.switch_off(world.south)
    assert (await world.client.get(ME)).status_code == 401
    started = await world.client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
    answer = await world.client.post(
        VERIFY, json={"attempt_id": started.json()["attempt_id"], "code": world.mail.code()}
    )
    assert (answer.status_code, answer.json()["code"]) == (403, "FORBIDDEN")


async def test_an_admins_change_ends_open_sessions_and_a_sign_in_that_waits_for_its_code(
    world: World, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    meera = await world.add_person(world.north, "meera", MEERA, "receptionist")
    account = f"/api/v1/staff-users/{meera}"
    await world.sign_in()
    async with api_client(world.settings, session_factory, mail=world.mail) as theirs:
        await world.sign_in(theirs, MEERA)
        refused = await world.client.patch(account, json={"password": "another long password"})
        assert (refused.status_code, refused.json()["error"]["code"]) == (409, "CONFLICT")
        assert "work email" in refused.json()["error"]["message"]
        assert (await theirs.get(ME)).status_code == 200, "the refused reset changed nothing"
        for changes in ({"role": "admin"}, {"active": False}):
            await world.sign_in(theirs, MEERA)
            waiting = await world.begin(theirs, MEERA)
            assert (await world.client.patch(account, json=changes)).status_code == 200
            assert (await theirs.get(ME)).status_code == 401
            late = await theirs.post(VERIFY, json=waiting)
            assert (late.status_code, late.json()["code"]) == (400, "LOGIN_STATE_INVALID")
    ended = await world.platform(
        "select staff_user_id, revoke_reason from staff_sessions order by created_at"
    )
    reasons = [reason for user, reason in ended if user == meera]
    assert reasons == ["role_changed", "role_changed", "admin"]
