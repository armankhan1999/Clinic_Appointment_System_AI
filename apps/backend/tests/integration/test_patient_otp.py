"""Patient sign-in by one-time code through the real patient API and database (P8-S03-AC1 to AC5, P8-S02-AC4;
frontend LLD 12.9). Two hospitals, Sunrise and Dawn, each on its own patient host.

Keys and the code sender are stand-ins at their ports (`patient_doubles`); everything else is the real path.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Coroutine
from contextvars import Context
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from clinic.api.app import create_app
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.config import Settings
from clinic.identity.app.patient_ports import NotConnectedOtpSender, OtpSender
from clinic.identity.infra.patient_access import SqlPatientAccess
from clinic.patients.app.holders import HolderLifecycle
from clinic.shared.crypto import Crypto, Field, UnconfiguredKeyWrapper
from clinic.shared.tenancy import Actor, TenantContext, tenant_scope

from ..unit.test_crypto import FakeKeyStore
from .factories import fictional_phone
from .patient_doubles import RecordingSender, local_crypto
from .test_patient_api import ADD_DOMAIN, ORGANISATION
from .test_platform_schema import add_cluster, add_tenant, on_schema
from .test_tenant_foundation import schema_tx

CHALLENGES = "/api/patient/v1/otp/challenges"
SESSION = "/api/patient/v1/session"
LOGOUT = "/api/patient/v1/session/logout"
COOKIE = "__Host-ss_pt"
SUNRISE, DAWN = "sunrise.example", "dawn.example"


async def outside[T](call: Coroutine[Any, Any, T]) -> T:
    """A browser's request: no tenant context comes with it, unlike the rest of the suite (conftest)."""
    return await asyncio.create_task(call, context=Context())


@dataclass
class Hospitals:
    settings: Settings
    tenants: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    ids: dict[str, uuid.UUID]
    crypto: Crypto = field(default_factory=local_crypto)

    def app(self, sender: OtpSender, crypto: Crypto | None = None) -> httpx.ASGITransport:
        settings = self.settings.model_copy(
            update={"env": "test", "db_platform_schema": self.settings.db_test_platform_schema}
        )
        app = create_app(
            settings,
            session_factory=self.session_factory,
            crypto=crypto or self.crypto,
            otp_sender=sender,
        )
        return httpx.ASGITransport(app=app)

    async def rows(self, host: str, sql: str, **params: object) -> list[Any]:
        async with schema_tx(self.tenants, self.settings.db_test_schema, self.ids[host]) as conn:
            return list((await conn.execute(text(sql), params)).all())


@pytest.fixture
async def hospitals(
    settings: Settings,
    platform_engine: AsyncEngine,
    migrator_engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    clean_platform: None,
) -> Hospitals:
    async with on_schema(platform_engine, settings.db_test_platform_schema) as conn:
        cluster = await add_cluster(conn)
        ids = {
            host: await add_tenant(conn, cluster, host.split(".")[0], status="active")
            for host in (SUNRISE, DAWN)
        }
        await conn.execute(
            ADD_DOMAIN,
            [
                {
                    "id": uuid.uuid7(),
                    "tenant": tenant,
                    "host": host,
                    "kind": "patient_web",
                    "status": "active",
                }
                for host, tenant in ids.items()
            ],
        )
        await conn.commit()
    for tenant in ids.values():
        async with schema_tx(migrator_engine, settings.db_test_schema, tenant) as owner:
            await owner.execute(ORGANISATION, {"tenant": tenant})
    return Hospitals(settings, migrator_engine, session_factory, ids)


@pytest.fixture
async def browser(hospitals: Hospitals) -> AsyncIterator[tuple[httpx.AsyncClient, RecordingSender]]:
    """A phone's browser on Sunrise's patient host."""
    sender = RecordingSender()
    async with httpx.AsyncClient(transport=hospitals.app(sender), base_url=f"https://{SUNRISE}") as client:
        client.headers["User-Agent"] = "pytest-phone"
        yield client, sender


async def test_a_code_opens_one_session_on_its_own_host_only_and_logout_ends_it(
    hospitals: Hospitals, browser: tuple[httpx.AsyncClient, RecordingSender]
) -> None:
    client, sender = browser
    new_number, known_number = fictional_phone(), fictional_phone()
    with capture_logs() as logs:
        first = await outside(client.post(CHALLENGES, json={"phone": known_number}))
        assert first.status_code == 201, first.text
        code = sender.last_code()
        signed_in = await outside(
            client.post(
                f"{CHALLENGES}/{first.json()['challenge_id']}/verify",
                json={"phone": known_number, "code": code},
            )
        )
        assert signed_in.status_code == 200, signed_in.text

        # P8-S03-AC1: a known and an unknown number get the same answer.
        known = await outside(client.post(CHALLENGES, json={"phone": known_number}))
        unknown = await outside(client.post(CHALLENGES, json={"phone": new_number}))
    assert (known.status_code, unknown.status_code) == (201, 201)
    assert known.json().keys() == unknown.json().keys() == first.json().keys()
    assert {known.json()["channel"], unknown.json()["channel"]} == {"whatsapp"}
    assert 290 <= unknown.json()["expires_in_seconds"] <= 300
    assert unknown.json()["destination_last4"] == new_number[-4:]

    # P8-S03-AC3: an HttpOnly, Secure, SameSite=Lax cookie bound to this exact host, and a CSRF token.
    cookie = signed_in.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=pt.")
    assert {"HttpOnly", "Secure", "SameSite=lax", "Path=/"} <= {part.strip() for part in cookie.split(";")}
    assert "domain" not in cookie.lower()
    session = signed_in.json()
    assert session["phone_last4"] == known_number[-4:]
    assert session["persons"] == []
    assert session["locale"] == "en"
    assert 7100 <= session["expires_in_seconds"] <= 7200

    again = await outside(client.get(SESSION))
    assert (again.status_code, again.json()["csrf_token"]) == (200, session["csrf_token"])

    # A code is used once.
    reused = await outside(
        client.post(
            f"{CHALLENGES}/{first.json()['challenge_id']}/verify", json={"phone": known_number, "code": code}
        )
    )
    assert (reused.status_code, reused.json()["code"]) == (400, "OTP_EXPIRED")

    # P8-S02-AC4: Sunrise's cookie means nothing on Dawn's host.
    token = client.cookies[COOKIE]
    async with httpx.AsyncClient(
        transport=hospitals.app(RecordingSender()), base_url=f"https://{DAWN}"
    ) as dawn:
        elsewhere = await outside(dawn.get(SESSION, headers={"Cookie": f"{COOKIE}={token}"}))
    assert (elsewhere.status_code, elsewhere.json()["code"]) == (401, "UNAUTHENTICATED")

    # A write without the CSRF token is refused; with it the session ends.
    forged = await outside(client.post(LOGOUT))
    assert (forged.status_code, forged.json()["reason"]) == (403, "csrf")
    ended = await outside(client.post(LOGOUT, headers={"X-CSRF-Token": session["csrf_token"]}))
    assert ended.status_code == 204
    assert (await outside(client.get(SESSION, headers={"Cookie": f"{COOKIE}={token}"}))).status_code == 401

    # E06-S01-AC4, P8-S03-AC4: the number is sealed and indexed; rows and logs carry its last 4 digits only.
    [holder] = await hospitals.rows(
        SUNRISE, "select id, phone_ct, phone_bidx, phone_last4, phone_verified_at from account_holders"
    )
    assert known_number.encode() not in holder.phone_ct
    keys = await hospitals.crypto.keys(
        TenantContext(hospitals.ids[SUNRISE], Actor(kind="system", audit_id="test"), "job", "check")
    )
    assert keys.open_text(Field("account_holders", "phone_ct"), holder.id, holder.phone_ct) == known_number
    assert len(holder.phone_bidx) == 32
    assert holder.phone_last4 == known_number[-4:]
    assert holder.phone_verified_at is not None
    assert await hospitals.rows(DAWN, "select id from account_holders") == []
    actions = await hospitals.rows(
        SUNRISE, "select action, actor_type, actor_id, args_json::text as args from audit_log order by id"
    )
    assert [row.action for row in actions] == [
        "patient.otp_requested",
        "patient.otp_verified",
        "patient.signed_in",
        "patient.otp_requested",
        "patient.otp_requested",
        "patient.signed_out",
    ]
    assert actions[-1].actor_type == "patient"
    for secret in (known_number, new_number, known_number[1:], code):
        assert not any(secret in row.args for row in actions)
        assert not any(secret in str(entry) for entry in logs)
    stored = await hospitals.rows(SUNRISE, "select destination_last4, code_hash from otp_challenges")
    assert {row.destination_last4 for row in stored} == {known_number[-4:], new_number[-4:]}
    assert all(code.encode() not in row.code_hash for row in stored)


async def test_two_answers_to_one_code_at_once_open_one_session(
    browser: tuple[httpx.AsyncClient, RecordingSender],
) -> None:
    client, sender = browser
    number = fictional_phone()
    sent = await outside(client.post(CHALLENGES, json={"phone": number}))
    verify = f"{CHALLENGES}/{sent.json()['challenge_id']}/verify"
    answers = await asyncio.gather(
        *[outside(client.post(verify, json={"phone": number, "code": sender.last_code()})) for _ in range(3)]
    )
    assert sorted(answer.status_code for answer in answers) == [200, 400, 400]


async def test_three_wrong_codes_lock_the_number_and_a_sixth_code_in_an_hour_is_refused(
    hospitals: Hospitals, browser: tuple[httpx.AsyncClient, RecordingSender]
) -> None:
    client, sender = browser
    number = fictional_phone()
    sent = await outside(client.post(CHALLENGES, json={"phone": number}))
    verify = f"{CHALLENGES}/{sent.json()['challenge_id']}/verify"
    wrong = "000000" if sender.last_code() != "000000" else "111111"
    answers = [await outside(client.post(verify, json={"phone": number, "code": wrong})) for _ in range(3)]
    assert [(a.status_code, a.json()["code"]) for a in answers] == [
        (400, "OTP_INVALID"),
        (400, "OTP_INVALID"),
        (429, "OTP_LOCKED"),
    ]
    assert [a.json().get("attempts_left") for a in answers[:2]] == [2, 1]
    # The lock holds for the right code too, and for new codes for 15 minutes (P8-S03-AC2).
    right = await outside(client.post(verify, json={"phone": number, "code": sender.last_code()}))
    assert (right.status_code, right.json()["code"]) == (429, "OTP_LOCKED")
    blocked = await outside(client.post(CHALLENGES, json={"phone": number}))
    assert (blocked.status_code, blocked.json()["code"]) == (429, "OTP_LOCKED")
    # 15 minutes from the third wrong code, less the round trips to the database since then.
    assert 840 <= int(blocked.headers["Retry-After"]) <= 900
    assert len(sender.sent) == 1
    # A code for another number of the same hospital is not affected.
    other = fictional_phone()
    sent_before = len(sender.sent)
    burst = await asyncio.gather(*[outside(client.post(CHALLENGES, json={"phone": other})) for _ in range(7)])
    assert sorted(answer.status_code for answer in burst) == [201] * 5 + [429] * 2
    refused = next(answer for answer in burst if answer.status_code == 429)
    assert refused.json()["code"] == "RATE_LIMITED"
    assert 0 < int(refused.headers["Retry-After"]) <= 3600
    assert len(sender.sent) - sent_before == 5, "the sixth and seventh codes are never sent"
    [locked] = await hospitals.rows(
        SUNRISE,
        "select count(*) from audit_log "
        "where action = 'patient.otp_locked' and args_json->>'destination_last4' is not null",
    )
    assert locked[0] == 1


async def test_sms_carries_the_code_when_whatsapp_fails_and_when_no_channel_does_the_patient_is_told_to_call(
    hospitals: Hospitals,
) -> None:
    number = fictional_phone()
    sms = RecordingSender(delivers_on="sms")
    async with httpx.AsyncClient(transport=hospitals.app(sms), base_url=f"https://{SUNRISE}") as client:
        by_sms = await outside(client.post(CHALLENGES, json={"phone": number}))
    assert (by_sms.status_code, by_sms.json()["channel"]) == (201, "sms")
    assert sms.sent[-1].first == "whatsapp", "WhatsApp is tried first (P8-S03-AC1)"
    [stored] = await hospitals.rows(SUNRISE, "select channel from otp_challenges")
    assert stored.channel == "sms"
    for sender in (RecordingSender(delivers_on=None), NotConnectedOtpSender()):
        async with httpx.AsyncClient(
            transport=hospitals.app(sender), base_url=f"https://{SUNRISE}"
        ) as client:
            with capture_logs() as logs:
                failed = await outside(client.post(CHALLENGES, json={"phone": number}))
        assert (failed.status_code, failed.json()["code"]) == (503, "PROVIDER_UNAVAILABLE")
        assert "call the hospital" in failed.json()["detail"]
        assert {entry["provider"] for entry in logs if entry["event"] == "otp_send_failed"}
    open_codes = await hospitals.rows(SUNRISE, "select id from otp_challenges where consumed_at is null")
    assert open_codes == []
    async with httpx.AsyncClient(
        transport=hospitals.app(RecordingSender(), Crypto(FakeKeyStore(), UnconfiguredKeyWrapper())),
        base_url=f"https://{SUNRISE}",
    ) as client:
        no_keys = await outside(client.post(CHALLENGES, json={"phone": number}))
        not_a_number = await outside(client.post(CHALLENGES, json={"phone": "12345 not a number"}))
    assert (no_keys.status_code, no_keys.json()["code"]) == (503, "SERVICE_UNAVAILABLE")
    assert (not_a_number.status_code, not_a_number.json()["code"]) == (422, "VALIDATION_ERROR")
    assert "12345" not in not_a_number.text


async def sign_in(client: httpx.AsyncClient, sender: RecordingSender, number: str) -> None:
    sent = await outside(client.post(CHALLENGES, json={"phone": number}))
    assert sent.status_code == 201, sent.text
    verify = f"{CHALLENGES}/{sent.json()['challenge_id']}/verify"
    answer = await outside(client.post(verify, json={"phone": number, "code": sender.last_code()}))
    assert answer.status_code == 200, answer.text


async def test_a_blocked_or_erased_holder_loses_every_session_and_open_code_at_that_hospital_only(
    hospitals: Hospitals,
) -> None:
    number, sender = fictional_phone(), RecordingSender()
    phone, laptop, dawn = (
        httpx.AsyncClient(transport=hospitals.app(sender), base_url=f"https://{host}")
        for host in (SUNRISE, SUNRISE, DAWN)
    )
    async with phone, laptop, dawn:
        for client in (phone, laptop, dawn):
            await sign_in(client, sender, number)
        pending = await outside(phone.post(CHALLENGES, json={"phone": number}))
        [holder] = await hospitals.rows(SUNRISE, "select id from account_holders")
        staff = TenantContext(
            hospitals.ids[SUNRISE], Actor(kind="staff", audit_id="desk"), "staff", "block-1"
        )
        lifecycle = HolderLifecycle(
            hospitals.session_factory, SqlPatientAccess(), SqlAuditWriter(b"audit-key")
        )
        with tenant_scope(staff):
            await lifecycle.block(holder.id)

        answers = [await outside(client.get(SESSION)) for client in (phone, laptop, dawn)]
        assert [answer.status_code for answer in answers] == [401, 401, 200], "Dawn's holder is another one"
        late = await outside(
            phone.post(
                f"{CHALLENGES}/{pending.json()['challenge_id']}/verify",
                json={"phone": number, "code": sender.last_code()},
            )
        )
        assert (late.status_code, late.json()["code"]) == (400, "OTP_EXPIRED")
        again = await outside(phone.post(CHALLENGES, json={"phone": number}))
        refused = await outside(
            phone.post(
                f"{CHALLENGES}/{again.json()['challenge_id']}/verify",
                json={"phone": number, "code": sender.last_code()},
            )
        )
        assert refused.status_code == 403, "a blocked holder gets no new session"

        # An erasure that ends access through the database alone is still refused at the next request.
        await hospitals.rows(
            DAWN,
            "update account_holders set status = 'erased', erased_at = now() where status = 'active' "
            "returning id",
        )
        assert (await outside(dawn.get(SESSION))).status_code == 401
    [counts] = await hospitals.rows(
        SUNRISE,
        "select (select count(*) from patient_sessions where revoked_at is not null), "
        "(select count(*) from audit_log where action = 'patients.holder_blocked')",
    )
    assert tuple(counts) == (2, 1)


async def test_a_session_ends_after_30_idle_minutes_or_2_hours(
    hospitals: Hospitals, browser: tuple[httpx.AsyncClient, RecordingSender]
) -> None:
    client, sender = browser
    for ageing in (
        "update patient_sessions set last_seen_at = now() - interval '31 minutes' "
        "where revoked_at is null returning id",
        "update patient_sessions set created_at = now() - interval '2 hours', "
        "expires_at = now() - interval '1 second' where revoked_at is null returning id",
    ):
        number = fictional_phone()
        sent = await outside(client.post(CHALLENGES, json={"phone": number}))
        verify = f"{CHALLENGES}/{sent.json()['challenge_id']}/verify"
        assert (
            await outside(client.post(verify, json={"phone": number, "code": sender.last_code()}))
        ).status_code == 200
        await hospitals.rows(SUNRISE, ageing)
        gone = await outside(client.get(SESSION))
        assert gone.status_code == 401
    revoked = await hospitals.rows(
        SUNRISE, "select count(*) from patient_sessions where revoked_at is not null"
    )
    assert revoked[0][0] == 2
