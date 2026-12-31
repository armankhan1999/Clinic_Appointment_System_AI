"""The operations API's sign-in edge (P3-S08-T03; backend LLD 7.5): the session cookie's attributes, the CSRF
check on writes, a dead session's cookie removed, and 503 while the operator roles have no passwords.

The database side (the sign-in functions, their limits and the two roles) is tested in
tests/integration/platform/test_operator_sign_in.py; here a store in memory answers as those functions do.
"""

import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from clinic.api.ops_app import create_ops_app
from clinic.identity.app.operator_access import OperatorAccess
from clinic.identity.domain.operator_sign_in import token_hash
from clinic.identity.infra.operator_sign_in import (
    ActiveGrant,
    Begun,
    Completed,
    LiveSession,
    NewOperatorSession,
    Opened,
    Renewed,
    SqlOperatorSignIn,
)
from clinic.shared.mail import Mail
from clinic.shared.passwords import hash_password

EMAIL, PASSWORD = "asha@slotsense.test", "a long operator password"
OPERATOR_ID = uuid.uuid7()


@dataclass
class Mailbox:
    sent: list[Mail] = field(default_factory=list)

    async def send(self, mail: Mail) -> None:
        self.sent.append(mail)

    def code(self) -> str:
        found = re.search(r"\b(\d{6})\b", self.sent[-1].text)
        assert found is not None
        return found.group(1)


class MemoryStore(SqlOperatorSignIn):
    """Answers as the p015 functions do for one operator, without a database."""

    def __init__(self, password_hash: str) -> None:
        self._hash = password_hash
        self.codes: dict[uuid.UUID, bytes] = {}
        self.live: dict[bytes, LiveSession] = {}
        self.ended: list[bytes] = []

    async def begin(self, lock_key: bytes, email: str) -> Begun:
        known = email == EMAIL
        return Begun(None, OPERATOR_ID if known else None, self._hash if known else None)

    async def open(
        self, attempt_id: uuid.UUID, operator_id: uuid.UUID, lock_key: bytes, code_hash: bytes
    ) -> Opened:
        self.codes[attempt_id] = code_hash
        return Opened("sent", datetime.now(UTC) + timedelta(minutes=10))

    async def renew(self, attempt_id: uuid.UUID, code_hash: bytes) -> Renewed:
        return Renewed("gone", None, None, None)

    async def complete(
        self,
        attempt_id: uuid.UUID,
        code_hash: bytes,
        new: NewOperatorSession,
        *,
        absolute: timedelta,
        idle: timedelta,
    ) -> Completed:
        if self.codes.pop(attempt_id, None) != code_hash:
            return Completed("wrong", 4, None, None, None)
        now = datetime.now(UTC)
        self.live[new.token_hash] = LiveSession(
            new.session_id, OPERATOR_ID, now + absolute, now, EMAIL, "Asha Rao", "support"
        )
        return Completed("signed_in", 0, None, OPERATOR_ID, now + absolute)

    async def resolve(self, token_hash: bytes, idle: timedelta) -> LiveSession | None:
        return self.live.get(token_hash)

    async def end(self, token_hash: bytes) -> bool:
        self.ended.append(token_hash)
        return self.live.pop(token_hash, None) is not None

    async def active_grants(self, operator_id: uuid.UUID) -> list[ActiveGrant]:
        return []


@pytest.fixture
async def store() -> MemoryStore:
    return MemoryStore(await hash_password(PASSWORD))


@pytest.fixture
def mailbox() -> Mailbox:
    return Mailbox()


@pytest.fixture
async def client(store: MemoryStore, mailbox: Mailbox) -> AsyncIterator[httpx.AsyncClient]:
    app = create_ops_app(OperatorAccess(store, secret=b"k" * 32, mail=mailbox), development=False)
    # https, so the client sends the __Host- cookie back as a browser would.
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://ops.test") as http:
        yield http


async def sign_in(client: httpx.AsyncClient, mailbox: Mailbox) -> httpx.Response:
    started = await client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert started.status_code == 200
    attempt_id = started.json()["attempt_id"]
    return await client.post("/auth/login/verify", json={"attempt_id": attempt_id, "code": mailbox.code()})


async def test_the_session_cookie_is_host_only_secure_http_only_and_strict(
    client: httpx.AsyncClient, mailbox: Mailbox
) -> None:
    verified = await sign_in(client, mailbox)
    assert verified.status_code == 200
    cookie = verified.headers["set-cookie"]
    assert cookie.startswith("__Host-ops_session=")
    attributes = {part.strip().lower() for part in cookie.split(";")[1:]}
    assert {"httponly", "secure", "path=/", "samesite=strict"} <= attributes
    assert not any(part.startswith("domain=") for part in attributes)
    assert verified.json()["operator"]["role"] == "support"
    assert verified.json()["csrf_token"]


async def test_a_wrong_password_and_an_unknown_email_get_the_same_answer(client: httpx.AsyncClient) -> None:
    wrong = await client.post("/auth/login", json={"email": EMAIL, "password": "not the password"})
    unknown = await client.post("/auth/login", json={"email": "nobody@slotsense.test", "password": PASSWORD})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"]


async def test_logout_needs_the_csrf_token_of_the_session(
    client: httpx.AsyncClient, mailbox: Mailbox, store: MemoryStore
) -> None:
    csrf = (await sign_in(client, mailbox)).json()["csrf_token"]
    refused = await client.post("/auth/logout")
    assert refused.status_code == 403
    assert refused.json()["code"] == "FORBIDDEN"
    assert store.live
    done = await client.post("/auth/logout", headers={"X-CSRF-Token": csrf})
    assert done.status_code == 204
    assert not store.live
    assert 'ops_session=""' in done.headers["set-cookie"]


async def test_a_dead_session_gets_401_and_loses_its_cookie(client: httpx.AsyncClient) -> None:
    client.cookies.set("__Host-ops_session", "not-a-live-token", domain="ops.test")
    answer = await client.get("/auth/me")
    assert answer.status_code == 401
    assert answer.json()["code"] == "UNAUTHENTICATED"
    assert 'ops_session=""' in answer.headers["set-cookie"]


async def test_signing_in_again_ends_the_browser_s_previous_session(
    client: httpx.AsyncClient, mailbox: Mailbox, store: MemoryStore
) -> None:
    await sign_in(client, mailbox)
    first = client.cookies["__Host-ops_session"]
    await sign_in(client, mailbox)
    assert token_hash(first) in store.ended
    assert token_hash(first) not in store.live


async def test_without_the_operator_roles_the_api_answers_503() -> None:
    transport = httpx.ASGITransport(app=create_ops_app(None, development=False))
    async with httpx.AsyncClient(transport=transport, base_url="https://ops.test") as http:
        answer = await http.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert answer.status_code == 503
    assert answer.json()["code"] == "SERVICE_UNAVAILABLE"
