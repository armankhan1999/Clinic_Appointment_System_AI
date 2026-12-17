"""Staff and operator identity of platform revision p002 on `platform_test` (P3-S01-T02; data LLD 2.5, 3.2,
3.3; controls CTL-09 and CTL-14).

Sessions keep only the SHA-256 of their token and the runtime role reaches them only through definer
functions (template T6); sign-in state is single use and short lived; an operator cannot approve their own
access grant; the app role reads only its own tenant's grants (template T2). Rows are arranged as
clinic_migrator, the owner; runtime calls run as clinic_test_app.
"""

import hashlib
import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import SchemaSet, Settings

from .test_platform_schema import add_cluster, add_tenant, on_schema, sqlstate

# The Phase 1 limits (services/staff_auth.py), passed by the service as it will pass its settings.
IDLE = timedelta(minutes=60)
TOUCH_AFTER = timedelta(minutes=1)
ABSOLUTE = timedelta(hours=12)

CREATE = text(
    "select * from create_staff_session(:id, :tenant, :user, :sub, :method, :hash, now(), null, "
    ":absolute, cast('203.0.113.7' as inet), 'pytest')"
)
RESOLVE = text("select * from resolve_staff_session(:hash, :idle, :touch)")
REVOKE = text("select revoke_staff_session(:user, :session, :reason)")


def token_hash() -> bytes:
    return hashlib.sha256(secrets.token_bytes(32)).digest()


# The one refusal of every operator function for a session that is not live (data LLD 2.5).
NO_SESSION = "no live operator session"
SIGN_IN = text(
    "insert into operator_sessions (operator_id, token_hash, expires_at, idle_expires_at, mfa_at) "
    "values (:operator, :hash, now() + interval '8 hours', now() + interval '15 minutes', now())"
)


async def sign_in(owner: AsyncConnection, operator_id: uuid.UUID) -> bytes:
    """A live session as the ops API opens it after the sign-in and MFA; returns the token's hash."""
    digest = token_hash()
    await owner.execute(SIGN_IN, {"operator": operator_id, "hash": digest})
    return digest


@asynccontextmanager
async def acting_as(conn: AsyncConnection, operator_id: uuid.UUID | None) -> AsyncIterator[None]:
    """The acting operator for rows a test arranges directly as the owner; cleared afterwards.

    The operator functions set slotsense.acting_operator_id from the presented session, per transaction. The
    guards and the audit trigger honour it only for writes made as the table owner, which no runtime role
    is, so only the owner can stand in for an operator, as these tests do.
    """
    value = "" if operator_id is None else str(operator_id)
    await conn.execute(
        text("select set_config('slotsense.acting_operator_id', :value, false)"), {"value": value}
    )
    try:
        yield
    finally:
        await conn.execute(text("select set_config('slotsense.acting_operator_id', '', false)"))


class AppRole:
    """clinic_test_app on `platform_test`, optionally inside one tenant's transaction context."""

    def __init__(self, engine: AsyncEngine, schema: str) -> None:
        self._engine, self._schema = engine, schema

    @asynccontextmanager
    async def connect(self, tenant_id: uuid.UUID | None = None) -> AsyncIterator[AsyncConnection]:
        async with on_schema(self._engine, self._schema) as conn:
            if tenant_id is not None:
                await conn.execute(
                    text("select set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant_id)}
                )
            yield conn


@pytest.fixture
def roles(settings: Settings) -> SchemaSet:
    return SchemaSet.named(settings, "test")


@pytest.fixture
async def owner(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    """clinic_migrator on `platform_test`; each statement commits so the app role sees the rows."""
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


@pytest.fixture
def app(settings: Settings, test_engine: AsyncEngine) -> AppRole:
    return AppRole(test_engine, settings.db_test_platform_schema)


async def two_tenants(owner: AsyncConnection) -> tuple[uuid.UUID, uuid.UUID]:
    cluster = await add_cluster(owner)
    return (
        await add_tenant(owner, cluster, "sunrise-hospitals", status="active"),
        await add_tenant(owner, cluster, "dawn-clinic", status="active"),
    )


async def link_identity(
    owner: AsyncConnection, sub: str, tenant_id: uuid.UUID, staff_user_id: uuid.UUID, status: str = "active"
) -> None:
    await owner.execute(
        text(
            "insert into staff_identity_index (id, cognito_sub, tenant_id, staff_user_id, status) "
            "values (:id, :sub, :tenant, :user, :status)"
        ),
        {"id": uuid.uuid7(), "sub": sub, "tenant": tenant_id, "user": staff_user_id, "status": status},
    )


BEGIN = text("select * from begin_staff_sign_in(:key, :email)")
OPEN = text("select * from open_staff_sign_in(:attempt, :identity, :key, :code)")
VERIFY = text("select * from verify_staff_sign_in_code(:attempt, :code)")
FINISH = text(
    "select finish_staff_sign_in(:attempt, :id, :user, :hash, null, :absolute, "
    "cast('203.0.113.7' as inet), 'pytest')"
)
LINK = text("select link_staff_identity(:user, :email)")
SET_PASSWORD = text("select set_staff_identity_password(:user, :hash)")
# Only its shape matters here: the database never checks a password (p006).
PASSWORD_HASH = "$argon2id$v=19$m=65536,t=3,p=4$" + "c2FsdHNhbHQ" + "$" + "aGFzaGhhc2hoYXNoaGFzaA"


async def use_tenant(conn: AsyncConnection, tenant_id: uuid.UUID | None) -> None:
    await conn.execute(
        text("select set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant_id or "")}
    )


async def new_identity(conn: AsyncConnection, tenant_id: uuid.UUID, staff_user_id: uuid.UUID) -> str:
    """The identity of one staff account, made with a password the first time; returns its email."""
    email = f"{staff_user_id.hex}@sunrise.example"
    await use_tenant(conn, tenant_id)
    await conn.execute(LINK, {"user": staff_user_id, "email": email})
    if (await conn.execute(BEGIN, {"key": lock_key(email), "email": email})).one().identity_id is None:
        await conn.execute(SET_PASSWORD, {"user": staff_user_id, "hash": PASSWORD_HASH})
    await use_tenant(conn, None)
    return email


async def open_attempt(conn: AsyncConnection, email: str, code_hash: bytes) -> uuid.UUID:
    """A sign-in whose password was right, waiting for its code."""
    attempt, key = uuid.uuid7(), lock_key(email)
    begun = (await conn.execute(BEGIN, {"key": key, "email": email})).one()
    opened = await conn.execute(
        OPEN, {"attempt": attempt, "identity": begun.identity_id, "key": key, "code": code_hash}
    )
    assert opened.one().outcome == "sent"
    return attempt


def lock_key(email: str) -> bytes:
    return hashlib.sha256(b"lock:" + email.encode()).digest()


async def new_session(
    conn: AsyncConnection,
    tenant_id: uuid.UUID,
    staff_user_id: uuid.UUID,
    digest: bytes,
    *,
    sub: str | None = None,
    method: str = "password_otp",
) -> uuid.UUID:
    session_id = uuid.uuid7()
    if method == "password_otp":
        code = token_hash()
        attempt = await open_attempt(conn, await new_identity(conn, tenant_id, staff_user_id), code)
        assert (await conn.execute(VERIFY, {"attempt": attempt, "code": code})).one().outcome == "verified"
        await use_tenant(conn, tenant_id)
        await conn.execute(
            FINISH,
            {
                "attempt": attempt,
                "id": session_id,
                "user": staff_user_id,
                "hash": digest,
                "absolute": ABSOLUTE,
            },
        )
        await use_tenant(conn, None)
        return session_id
    parameters = {
        "id": session_id,
        "tenant": tenant_id,
        "user": staff_user_id,
        "sub": sub,
        "method": method,
        "hash": digest,
        "absolute": ABSOLUTE,
    }
    assert await conn.scalar(CREATE, parameters) == session_id
    return session_id


async def test_a_staff_session_keeps_only_the_sha256_of_its_token(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P3-S01-AC1: the row holds the token's hash only; the app role cannot read the table itself."""
    tenant_a, _ = await two_tenants(owner)
    user = uuid.uuid7()
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).digest()
    async with app.connect() as conn:
        session_id = await new_session(conn, tenant_a, user, digest)
        await conn.commit()
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(text("select count(*) from staff_sessions"))
        assert sqlstate(caught.value) == "42501"
    row = (
        await owner.execute(
            text("select s.*, cast(s as text) as whole from staff_sessions s where id = :id"),
            {"id": session_id},
        )
    ).one()
    assert (row.tenant_id, row.staff_user_id, row.token_hash, row.auth_method) == (
        tenant_a,
        user,
        digest,
        "password_otp",
    )
    assert token not in row.whole
    assert row.expires_at > row.created_at
    async with app.connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await new_session(conn, tenant_a, uuid.uuid7(), token.encode())
        assert sqlstate(caught.value) == "22023"


async def test_resolve_returns_the_tenant_and_counts_activity_only_when_asked(
    owner: AsyncConnection, app: AppRole
) -> None:
    tenant_a, _ = await two_tenants(owner)
    user, digest = uuid.uuid7(), token_hash()
    async with app.connect() as conn:
        session_id = await new_session(conn, tenant_a, user, digest)
        await conn.commit()
    await owner.execute(
        text("update staff_sessions set last_seen_at = now() - interval '5 minutes' where id = :id"),
        {"id": session_id},
    )
    seen_long_ago = text(
        "select last_seen_at < now() - interval '4 minutes' from staff_sessions where id = :id"
    )
    async with app.connect() as conn:
        poll = (await conn.execute(RESOLVE, {"hash": digest, "idle": IDLE, "touch": None})).one()
        await conn.commit()
    assert await owner.scalar(seen_long_ago, {"id": session_id}) is True
    async with app.connect() as conn:
        found = (await conn.execute(RESOLVE, {"hash": digest, "idle": IDLE, "touch": TOUCH_AFTER})).one()
        unknown = (await conn.execute(RESOLVE, {"hash": token_hash(), "idle": IDLE, "touch": None})).all()
        await conn.commit()
    assert await owner.scalar(seen_long_ago, {"id": session_id}) is False
    assert (poll.session_id, poll.tenant_id, poll.staff_user_id, poll.tenant_status) == (
        session_id,
        tenant_a,
        user,
        "active",
    )
    assert (found.session_id, found.auth_method, found.db_cluster_id is not None) == (
        session_id,
        "password_otp",
        True,
    )
    assert unknown == []


async def test_idle_and_absolute_limits_end_a_session(owner: AsyncConnection, app: AppRole) -> None:
    """P3-S01-AC3 at the data layer: past 60 minutes idle or the absolute expiry, the lookup finds nothing."""
    tenant_a, _ = await two_tenants(owner)
    idle_digest, old_digest = token_hash(), token_hash()
    async with app.connect() as conn:
        idle_id = await new_session(conn, tenant_a, uuid.uuid7(), idle_digest)
        old_id = await new_session(conn, tenant_a, uuid.uuid7(), old_digest)
        await conn.commit()
    await owner.execute(
        text("update staff_sessions set last_seen_at = now() - interval '61 minutes' where id = :id"),
        {"id": idle_id},
    )
    await owner.execute(
        text(
            "update staff_sessions set created_at = now() - interval '13 hours', "
            "last_seen_at = now(), expires_at = now() - interval '1 hour' where id = :id"
        ),
        {"id": old_id},
    )
    async with app.connect() as conn:
        assert (
            await conn.execute(RESOLVE, {"hash": idle_digest, "idle": IDLE, "touch": TOUCH_AFTER})
        ).all() == []
        assert (
            await conn.execute(RESOLVE, {"hash": old_digest, "idle": IDLE, "touch": TOUCH_AFTER})
        ).all() == []
        await conn.commit()
    async with app.connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(RESOLVE, {"hash": idle_digest, "idle": None, "touch": None})
        assert sqlstate(caught.value) == "22023"
    rows = await owner.execute(
        text("select id, revoke_reason from staff_sessions where id in (:a, :b)"), {"a": idle_id, "b": old_id}
    )
    reasons = {row.id: row.revoke_reason for row in rows}
    assert reasons == {idle_id: "idle", old_id: None}
    with pytest.raises(IntegrityError, match="ck_staff_sessions_expires_at"):
        await owner.execute(
            text(
                "update staff_sessions set expires_at = created_at + interval '12 hours 1 second' "
                "where id = :id"
            ),
            {"id": old_id},
        )


async def test_revoking_takes_the_tenant_from_the_transaction_context(
    owner: AsyncConnection, app: AppRole
) -> None:
    """Data LLD 3.3: revoke reaches only the caller's tenant; without a context it fails closed."""
    tenant_a, tenant_b = await two_tenants(owner)
    user_a, user_b = uuid.uuid7(), uuid.uuid7()
    async with app.connect() as conn:
        first = await new_session(conn, tenant_a, user_a, token_hash())
        await new_session(conn, tenant_a, user_a, token_hash())
        other = await new_session(conn, tenant_b, user_b, token_hash())
        await conn.commit()
    async with app.connect(tenant_a) as conn:
        assert await conn.scalar(REVOKE, {"user": user_a, "session": first, "reason": "logout"}) == 1
        assert await conn.scalar(REVOKE, {"user": user_b, "session": other, "reason": "admin"}) == 0
        assert await conn.scalar(REVOKE, {"user": user_a, "session": None, "reason": "mfa_reset"}) == 1
        await conn.commit()
    async with app.connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.scalar(REVOKE, {"user": user_b, "session": None, "reason": "admin"})
        assert sqlstate(caught.value) == "42501"
    rows = (
        await owner.execute(text("select tenant_id, revoke_reason, revoked_at from staff_sessions"))
    ).all()
    assert sorted((str(tenant), reason or "") for tenant, reason, _ in rows) == sorted(
        [(str(tenant_a), "logout"), (str(tenant_a), "mfa_reset"), (str(tenant_b), "")]
    )
    assert all((reason is None) == (revoked_at is None) for _, reason, revoked_at in rows)


async def test_a_cognito_session_needs_an_active_identity_link(owner: AsyncConnection, app: AppRole) -> None:
    tenant_a, tenant_b = await two_tenants(owner)
    user = uuid.uuid7()
    await link_identity(owner, "sub-1", tenant_a, user)
    async with app.connect() as conn:
        await new_session(conn, tenant_a, user, token_hash(), sub="sub-1", method="cognito")
        await conn.commit()
    for tenant, staff_user in ((tenant_b, user), (tenant_a, uuid.uuid7())):
        async with app.connect() as conn:
            with pytest.raises(DBAPIError) as caught:
                await new_session(conn, tenant, staff_user, token_hash(), sub="sub-1", method="cognito")
            assert sqlstate(caught.value) == "42501"
    with pytest.raises(IntegrityError, match="ck_staff_sessions_cognito_sub"):
        await owner.execute(
            text(
                "insert into staff_sessions (tenant_id, staff_user_id, token_hash, auth_method, expires_at) "
                "values (:tenant, :user, :hash, 'cognito_federated', now() + interval '1 hour')"
            ),
            {"tenant": tenant_a, "user": user, "hash": token_hash()},
        )


async def test_staff_tenants_for_sub_lists_only_active_links(owner: AsyncConnection, app: AppRole) -> None:
    tenant_a, tenant_b = await two_tenants(owner)
    user_a, user_b = uuid.uuid7(), uuid.uuid7()
    await link_identity(owner, "sub-2", tenant_a, user_a)
    await link_identity(owner, "sub-2", tenant_b, user_b, status="disabled")
    await link_identity(owner, "sub-3", tenant_b, uuid.uuid7())
    with pytest.raises(IntegrityError, match="uq_staff_identity_index_cognito_sub_tenant_id"):
        await link_identity(owner, "sub-2", tenant_a, uuid.uuid7())
    async with app.connect() as conn:
        rows = (await conn.execute(text("select * from staff_tenants_for_sub('sub-2')"))).all()
        none = (await conn.execute(text("select * from staff_tenants_for_sub('sub-unknown')"))).all()
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(text("select count(*) from staff_identity_index"))
        assert sqlstate(caught.value) == "42501"
    assert [(row.tenant_id, row.staff_user_id, row.tenant_status) for row in rows] == [
        (tenant_a, user_a, "active")
    ]
    assert none == []


LOGIN_STATE = text(
    "insert into oidc_login_states (id, tenant_id, client, state_hash, nonce_hash, bind_hash, "
    "pkce_verifier_ct, redirect_path, expires_at) values (:id, :tenant, :client, :state, :nonce, :bind, :ct, "
    ":path, now() + cast(:ttl as interval))"
)
CONSUME = text("select * from consume_oidc_login_state(:client, :state, :bind)")
DIRECT_CONSUME = text(
    "update oidc_login_states set consumed_at = now() "
    "where state_hash = :state and consumed_at is null and expires_at > now() returning id"
)


BIND = hashlib.sha256(b"bind-cookie-of-this-browser").digest()


def login_state(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "id": uuid.uuid7(),
        "tenant": None,
        "client": "staff_web",
        "state": token_hash(),
        "nonce": token_hash(),
        "bind": BIND,
        "ct": secrets.token_bytes(80),
        "path": "/today",
        "ttl": timedelta(minutes=10),
    }
    return values | overrides


async def test_a_login_state_is_single_use_and_lives_at_most_10_minutes(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P3-S01-AC4 at the data layer: a replayed or expired state finds nothing; state and nonce are hashes."""
    state, expired = token_hash(), token_hash()
    await owner.execute(LOGIN_STATE, login_state(state=state))
    consume = {"client": "staff_web", "state": state, "bind": BIND}
    async with app.connect() as conn:
        assert [row.redirect_path for row in await conn.execute(CONSUME, consume)] == ["/today"]
        assert (await conn.execute(CONSUME, consume)).all() == []
        await conn.commit()
    await owner.execute(LOGIN_STATE, login_state(state=expired, ttl=timedelta(milliseconds=1)))
    await owner.execute(text("select pg_sleep(0.01)"))
    async with app.connect() as conn:
        assert (await conn.execute(CONSUME, consume | {"state": expired})).all() == []
    with pytest.raises(IntegrityError, match="ck_oidc_login_states_expires_at"):
        await owner.execute(LOGIN_STATE, login_state(ttl=timedelta(minutes=10, seconds=1)))
    with pytest.raises(IntegrityError, match="ck_oidc_login_states_hashes"):
        await owner.execute(LOGIN_STATE, login_state(state=b"raw-state-from-the-callback"))
    for path in ("//evil.example", "https://evil.example", "/\\evil.example", "/a b", "today", "/x\n"):
        with pytest.raises(IntegrityError, match="ck_oidc_login_states_redirect_path"):
            await owner.execute(LOGIN_STATE, login_state(path=path))
    with pytest.raises(IntegrityError, match="ck_oidc_login_states_tenant_id"):
        await owner.execute(LOGIN_STATE, login_state(client="ops", tenant=uuid.uuid7()))
    async with app.connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(DIRECT_CONSUME, {"state": state})
        assert sqlstate(caught.value) == "42501"


async def add_operator(owner: AsyncConnection, name: str, email: str | None = None) -> uuid.UUID:
    operator_id = uuid.uuid7()
    await owner.execute(
        text(
            "insert into operators (id, cognito_sub, email, display_name, role) "
            "values (:id, :sub, :email, :name, 'support')"
        ),
        {
            "id": operator_id,
            "sub": f"sub-{operator_id}",
            "email": email or f"{name}@slotsense.example",
            "name": name.title(),
        },
    )
    return operator_id


REQUEST_GRANT = text(
    "select request_operator_access(:session, :tenant, :reason, 'SUP-2027-000042', null, :scope, :required)"
)
APPROVE_GRANT = text("select approve_operator_access(:session, :id, :window)")


async def request_grant(
    owner: AsyncConnection,
    tenant_id: uuid.UUID,
    operator_id: uuid.UUID,
    *,
    scope: str = "read_only",
    required: bool = False,
    reason: str = "Investigate the reminder failures reported on the ticket",
) -> uuid.UUID:
    """P3-S08-AC2: the operator who needs access asks for it, from a session of their own."""
    parameters = {
        "session": await sign_in(owner, operator_id),
        "tenant": tenant_id,
        "reason": reason,
        "scope": scope,
        "required": required,
    }
    value = await owner.scalar(REQUEST_GRANT, parameters)
    assert value is not None
    return uuid.UUID(str(value))


async def approve_grant(
    owner: AsyncConnection,
    grant_id: uuid.UUID,
    approver: uuid.UUID,
    window: timedelta | None = timedelta(hours=2),
) -> object:
    parameters = {"session": await sign_in(owner, approver), "id": grant_id, "window": window}
    return await owner.scalar(APPROVE_GRANT, parameters)


async def test_an_operator_grant_needs_a_second_operator_and_at_most_2_hours(owner: AsyncConnection) -> None:
    """CTL-14 and P3-S08 (data LLD 3.2): no self-approval, a 2-hour ceiling, write scope needs the tenant."""
    tenant_a, _ = await two_tenants(owner)
    asker, approver = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    read_only = await request_grant(owner, tenant_a, asker)
    for window in (timedelta(hours=2, seconds=1), timedelta(0), None):
        with pytest.raises(DBAPIError) as caught:
            await approve_grant(owner, read_only, approver, window)
        assert sqlstate(caught.value) == "22023", window
    with pytest.raises(IntegrityError, match="ck_operator_access_grants_window"):
        await owner.execute(
            text(
                "update operator_access_grants set starts_at = now(), "
                "expires_at = now() + interval '2 hours 1 second' where id = :id"
            ),
            {"id": read_only},
        )
    assert await approve_grant(owner, read_only, approver) == read_only
    write = await request_grant(owner, tenant_a, asker, scope="support_write")
    await approve_grant(owner, write, approver)
    with pytest.raises(IntegrityError, match="ck_operator_access_grants_tenant"):
        await owner.execute(
            text("update operator_access_grants set status = 'active' where id = :id"), {"id": write}
        )
    with pytest.raises(DBAPIError) as caught:
        await request_grant(owner, tenant_a, asker, reason="too short")
    assert sqlstate(caught.value) == "22023"
    async with acting_as(owner, asker):
        with pytest.raises(IntegrityError, match="ck_operator_access_grants_reason"):
            await owner.execute(
                text(
                    "insert into operator_access_grants (tenant_id, operator_id, reason, ticket_ref, scope) "
                    "values (:tenant, :operator, 'too short', 'SUP-1', 'read_only')"
                ),
                {"tenant": tenant_a, "operator": asker},
            )
    with pytest.raises(IntegrityError, match="ux_operators_email"):
        await add_operator(owner, "asha-again", email="Asha@SlotSense.example")


async def test_an_operator_session_keeps_a_hash_and_proven_mfa(owner: AsyncConnection) -> None:
    operator = await add_operator(owner, "meera")
    insert = text(
        "insert into operator_sessions (operator_id, token_hash, expires_at, idle_expires_at, mfa_at) "
        "values (:operator, :hash, now() + interval '8 hours', now() + interval '30 minutes', "
        "now() - cast(:mfa_age as interval))"
    )
    await owner.execute(insert, {"operator": operator, "hash": token_hash(), "mfa_age": timedelta(minutes=1)})
    with pytest.raises(IntegrityError, match="ck_operator_sessions_token_hash"):
        await owner.execute(
            insert, {"operator": operator, "hash": b"raw-cookie", "mfa_age": timedelta(minutes=1)}
        )
    with pytest.raises(IntegrityError, match="mfa_at"):
        await owner.execute(insert, {"operator": operator, "hash": token_hash(), "mfa_age": None})


async def test_a_tenant_reads_only_its_own_access_grants(owner: AsyncConnection, app: AppRole) -> None:
    """Template T2 tenant_read: another tenant's rows are invisible; no context fails with 42501."""
    tenant_a, tenant_b = await two_tenants(owner)
    asker = await add_operator(owner, "john")
    for tenant in (tenant_a, tenant_b, tenant_b):
        await request_grant(owner, tenant, asker)
    async with app.connect(tenant_a) as conn:
        seen = (await conn.execute(text("select tenant_id from operator_access_grants"))).scalars().all()
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(
                text("update operator_access_grants set tenant_approved_by = :me"), {"me": uuid.uuid7()}
            )
        assert sqlstate(caught.value) == "42501"
    async with app.connect(tenant_b) as conn:
        assert await conn.scalar(text("select count(*) from operator_access_grants")) == 2
    async with app.connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(text("select count(*) from operator_access_grants"))
        assert sqlstate(caught.value) == "42501"
    assert seen == [tenant_a]


async def test_the_platform_tenant_helper_is_the_tenant_schema_helper(app: AppRole) -> None:
    """The T2 policies call platform.current_tenant_id(), which defers to the tenant schema's helper."""
    tenant = uuid.uuid7()
    async with app.connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(text("select current_tenant_id()"))
        assert sqlstate(caught.value) == "42501"
    async with app.connect(tenant) as conn:
        assert await conn.scalar(text("select current_tenant_id()")) == tenant


async def test_role_templates_and_identity_providers_reject_malformed_rows(
    owner: AsyncConnection, app: AppRole
) -> None:
    tenant_a, _ = await two_tenants(owner)
    template = text(
        "insert into role_templates (id, code, name, permissions) "
        "values (:id, :code, 'Front-desk executive', cast(:permissions as text[]))"
    )
    await owner.execute(
        template,
        {"id": uuid.uuid7(), "code": "receptionist", "permissions": ["appointments.book", "patients.read"]},
    )
    for permissions in (["Appointments.Book"], ["appointments"], ["a.b", ""], ["a.b", None]):
        with pytest.raises(IntegrityError, match="ck_role_templates_permissions"):
            await owner.execute(
                template, {"id": uuid.uuid7(), "code": "bad_role", "permissions": permissions}
            )
    connection = text(
        "insert into idp_connections (id, tenant_id, protocol, cognito_provider_name, display_name, issuer, "
        "client_id, client_secret_ct, enc_key_version) values (:id, :tenant, :protocol, :provider, "
        "'Sunrise single sign-on', :issuer, :client, :secret, 1)"
    )
    oidc = {
        "tenant": tenant_a,
        "protocol": "oidc",
        "provider": "sunrise-oidc",
        "issuer": "https://login.sunrise.example",
        "client": "client-1",
        "secret": secrets.token_bytes(48),
    }
    await owner.execute(connection, {**oidc, "id": uuid.uuid7()})
    with pytest.raises(IntegrityError, match="ck_idp_connections_protocol"):
        await owner.execute(connection, {**oidc, "id": uuid.uuid7(), "provider": "sunrise-2", "issuer": None})
    with pytest.raises(IntegrityError, match="ck_idp_connections_protocol"):
        await owner.execute(
            connection, {**oidc, "id": uuid.uuid7(), "provider": "sunrise-3", "protocol": "saml"}
        )
    async with app.connect(tenant_a) as conn:
        assert await conn.scalar(text("select count(*) from role_templates")) == 1
        assert await conn.scalar(text("select count(*) from idp_connections")) == 1
        assert await conn.scalar(text("select display_name from idp_connections")) == "Sunrise single sign-on"
        await conn.commit()
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(text("select client_secret_ct from idp_connections"))
        assert sqlstate(caught.value) == "42501"
        await conn.rollback()
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(template, {"id": uuid.uuid7(), "code": "x_y", "permissions": []})
        assert sqlstate(caught.value) == "42501"


async def test_operators_cannot_mint_staff_sessions_or_identity_links(
    settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    """CTL-14 (no "log in as"): operators read, revoke and delete staff sessions, never write one. No
    runtime role reads an operator session's token hash, and grants change through the operator functions
    apart from their start and expiry. The ops role opens no operator session, changes no operator and reads
    no password hash, or it could sign in as a second operator and approve its own request (D-71)."""
    schema = settings.db_test_platform_schema
    tables = ["operators", "operator_sessions", "operator_access_grants", "idp_connections",
              "idp_connection_domains", "staff_identity_index", "staff_sessions", "oidc_login_states",
              "role_templates"]  # fmt: skip
    runtime = [roles.app_role, roles.gateway_role, roles.maintenance_role, roles.platform_ops_role]
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select r, t, p from unnest(cast(:roles as text[])) r, unnest(cast(:tables as text[])) t, "
                "unnest(cast(:privileges as text[])) p "
                "where has_table_privilege(r, format('%I.%I', cast(:schema as text), t), p)"
            ),
            {
                "roles": runtime,
                "tables": tables,
                "privileges": ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"],
                "schema": schema,
            },
        )
        granted = {(role, table, privilege) for role, table, privilege in rows}
        # Every column of the tables with column grants, so a later column cannot quietly become writable.
        columns = await conn.execute(
            text(
                "select r, c.relname, a.attname, p from pg_attribute a join pg_class c on c.oid = a.attrelid "
                "join pg_namespace n on n.oid = c.relnamespace, unnest(cast(:roles as text[])) r, "
                "unnest(cast(:privileges as text[])) p "
                "where n.nspname = :schema and c.relname = any(cast(:tables as text[])) "
                "and a.attnum > 0 and not a.attisdropped and has_column_privilege(r, a.attrelid, a.attnum, "
                "p) "
                "and not has_table_privilege(r, c.oid, p)"
            ),
            {
                "roles": runtime,
                "privileges": ["SELECT", "INSERT", "UPDATE"],
                "schema": schema,
                "tables": tables,
            },
        )
        by_column = {(role, table, column, privilege) for role, table, column, privilege in columns}
    ops, dml = roles.platform_ops_role, ("SELECT", "INSERT", "UPDATE", "DELETE")
    readers = (roles.app_role, roles.gateway_role, roles.maintenance_role)
    assert granted == (
        {(ops, table, p) for table in ("idp_connections", "role_templates") for p in dml}
        | {(ops, "idp_connection_domains", p) for p in ("SELECT", "INSERT", "DELETE")}
        | {(ops, "operator_access_grants", "SELECT")}
        | {(ops, "operator_sessions", "DELETE")}
        | {
            (ops, table, p)
            for table in ("staff_sessions", "staff_identity_index")
            for p in ("SELECT", "DELETE")
        }
        | {
            (roles.app_role, table, "SELECT")
            for table in ("operator_access_grants", "idp_connection_domains")
        }
        | {(role, "role_templates", "SELECT") for role in readers}
    )
    operator_reads = {"id", "cognito_sub", "email", "display_name", "role", "status", "last_login_at",
                      "created_at", "updated_at", "version"}  # fmt: skip
    session_reads = {"id", "operator_id", "created_at", "expires_at", "idle_expires_at", "last_seen_at",
                     "mfa_at", "created_ip", "user_agent", "revoked_at"}  # fmt: skip
    tenant_reads = {"id", "tenant_id", "protocol", "cognito_provider_name", "display_name", "issuer",
                    "client_id", "saml_metadata_url", "status", "created_at", "updated_at",
                    "version"}  # fmt: skip
    assert by_column == (
        {(ops, "operator_access_grants", "status", "UPDATE")}
        | {(ops, "operators", column, "SELECT") for column in operator_reads}
        | {(ops, "operator_sessions", column, "SELECT") for column in session_reads}
        | {(ops, "operator_sessions", "revoked_at", "UPDATE")}
        | {(ops, "staff_sessions", column, "UPDATE") for column in ("revoked_at", "revoke_reason")}
        | {(ops, "staff_identity_index", column, "UPDATE") for column in ("status", "updated_at")}
        | {(roles.app_role, "idp_connections", column, "SELECT") for column in tenant_reads}
    )
