"""Operator sign-in of platform revision p015 (P3-S08-T03; D-71; control CTL-14).

Only the sign-in role runs the sign-in functions; the ops role, which decides two-person requests, can neither
open a session nor read a password or token hash, so it cannot sign a second operator in and approve its own
request. A code opens one session, with its MFA time, and the session and the operator's change are audited
without hashes. The sign-in functions are SECURITY DEFINER, so the owner runs their logic here as any caller
would; the sign-in role's own rights are read from the catalog.
"""

import secrets
import subprocess
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import DbTarget, SchemaSet, Settings
from clinic.db.session import make_engine
from clinic.identity.domain.operator_sign_in import code_hash, lock_key, token_hash
from clinic.identity.infra.operator_sign_in import SqlOperatorSignIn
from clinic.shared.passwords import hash_password

from ...revisions import platform_revision
from ..conftest import run_alembic
from ..test_platform_schema import add_cluster, add_tenant, on_schema, sqlstate

SECRET = secrets.token_bytes(32)
ABSOLUTE, IDLE = timedelta(hours=8), timedelta(minutes=15)
SIGN_IN_FUNCTIONS = (
    "begin_operator_sign_in(bytea, text)",
    "open_operator_sign_in(uuid, uuid, bytea, bytea)",
    "renew_operator_sign_in_code(uuid, bytea)",
    "complete_operator_sign_in(uuid, bytea, uuid, bytea, interval, interval, inet, text)",
)
BEGIN = text("select * from begin_operator_sign_in(:key, :email)")
OPEN = text("select * from open_operator_sign_in(:attempt, :operator, :key, :code)")
COMPLETE = text(
    "select * from complete_operator_sign_in(:attempt, :code, :session, :token, :absolute, :idle, "
    "cast('203.0.113.9' as inet), 'pytest')"
)
RESOLVE = text("select * from resolve_operator_session(:token, :idle)")


@pytest.fixture
def roles(settings: Settings) -> SchemaSet:
    return SchemaSet.named(settings, "test")


@pytest.fixture
async def owner(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


@pytest.fixture
async def ops_engine(settings: Settings, platform_migrated: None) -> AsyncIterator[AsyncEngine]:
    """clinic_test_platform_ops on the test platform schema."""
    targets = DbTarget.operator_roles(settings, "test")
    assert targets is not None, "set DB_TEST_OPS_SIGNIN_PASSWORD and DB_TEST_PLATFORM_OPS_PASSWORD"
    engine = make_engine(targets[1], settings, null_pool=True)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def ops(settings: Settings, ops_engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """clinic_test_platform_ops, each statement its own transaction."""
    async with on_schema(ops_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


async def add_operator(owner: AsyncConnection, email: str, password: str) -> uuid.UUID:
    operator_id = uuid.uuid7()
    await owner.execute(
        text(
            "insert into operators (id, email, display_name, role, password_hash) "
            "values (:id, :email, 'Test operator', 'support', :hash)"
        ),
        {"id": operator_id, "email": email, "hash": await hash_password(password)},
    )
    return operator_id


async def code_sent(owner: AsyncConnection, email: str) -> tuple[uuid.UUID, str, uuid.UUID]:
    """A right password: the attempt, its code and the operator, as the API gets them."""
    key = lock_key(SECRET, email)
    begun = (await owner.execute(BEGIN, {"key": key, "email": email})).one()
    assert begun.locked_until is None
    assert begun.operator_id is not None
    assert begun.password_hash
    attempt, code = uuid.uuid7(), f"{secrets.randbelow(10**6):06}"
    opened = (
        await owner.execute(
            OPEN,
            {
                "attempt": attempt,
                "operator": begun.operator_id,
                "key": key,
                "code": code_hash(SECRET, attempt, code),
            },
        )
    ).one()
    assert opened.outcome == "sent"
    return attempt, code, begun.operator_id


async def complete(owner: AsyncConnection, attempt: uuid.UUID, code: str, token: str) -> Any:
    return (
        await owner.execute(
            COMPLETE,
            {
                "attempt": attempt,
                "code": code_hash(SECRET, attempt, code),
                "session": uuid.uuid7(),
                "token": token_hash(token),
                "absolute": ABSOLUTE,
                "idle": IDLE,
            },
        )
    ).one()


async def signed_in(owner: AsyncConnection, email: str) -> bytes:
    attempt, code, _ = await code_sent(owner, email)
    token = secrets.token_urlsafe(32)
    assert (await complete(owner, attempt, code, token)).outcome == "signed_in"
    return token_hash(token)


async def refused(conn: AsyncConnection, statement: str, values: dict[str, object] | None = None) -> str:
    with pytest.raises(DBAPIError) as caught:
        await conn.execute(text(statement), values or {})
    return str(sqlstate(caught.value))


async def test_only_the_sign_in_role_signs_in_and_the_ops_role_cannot_open_a_session(
    settings: Settings, roles: SchemaSet, owner: AsyncConnection, ops: AsyncConnection
) -> None:
    schema = settings.db_test_platform_schema
    rights = text(
        "select has_function_privilege(:role, :function, 'EXECUTE') as can_run, "
        "has_table_privilege(:role, :schema || '.operator_sessions', 'INSERT') as can_insert, "
        "has_column_privilege(:role, :schema || '.operators', 'password_hash', 'SELECT') as reads_hash"
    )
    for function in SIGN_IN_FUNCTIONS:
        for role, can_run in (
            (roles.ops_signin_role, True),
            (roles.platform_ops_role, False),
            (roles.app_role, False),
        ):
            values = {"role": role, "function": f"{schema}.{function}", "schema": schema}
            row = (await owner.execute(rights, values)).one()
            assert (row.can_run, row.can_insert, row.reads_hash) == (can_run, False, False), (role, function)
    ending = f"{schema}.end_operator_session(bytea)"
    for role, can_run in ((roles.platform_ops_role, True), (roles.ops_signin_role, False)):
        row = (await owner.execute(rights, {"role": role, "function": ending, "schema": schema})).one()
        assert row.can_run is can_run, role

    operator_id = await add_operator(owner, "ops-b@slotsense.test", "a long test password 1")
    assert (
        await refused(
            ops,
            "insert into operator_sessions (operator_id, token_hash, expires_at, idle_expires_at, mfa_at) "
            "values (:operator, :hash, now() + interval '1 hour', now() + interval '15 minutes', now())",
            {"operator": operator_id, "hash": token_hash("planted")},
        )
        == "42501"
    )
    begin = "select * from begin_operator_sign_in(:key, 'ops-b@slotsense.test')"
    assert await refused(ops, begin, {"key": SECRET}) == "42501"
    assert await refused(ops, "select password_hash from operators") == "42501"
    assert await refused(ops, "select token_hash from operator_sessions") == "42501"
    assert await refused(ops, "update operators set last_login_at = now()") == "42501"


async def test_a_code_opens_one_session_with_its_mfa_time_and_the_sign_in_is_audited(
    owner: AsyncConnection, ops: AsyncConnection
) -> None:
    email = "ops-a@slotsense.test"
    operator_id = await add_operator(owner, email, "a long test password 2")
    attempt, code, found = await code_sent(owner, email)
    assert found == operator_id
    wrong = "000000" if code != "000000" else "111111"
    first = await complete(owner, attempt, wrong, secrets.token_urlsafe(32))
    assert (first.outcome, first.attempts_left) == ("wrong", 4)

    token = secrets.token_urlsafe(32)
    done = await complete(owner, attempt, code, token)
    assert (done.outcome, done.operator_id) == ("signed_in", operator_id)
    # A code works once.
    assert (await complete(owner, attempt, code, secrets.token_urlsafe(32))).outcome == "gone"

    session = (
        await owner.execute(
            text(
                "select s.id, s.mfa_at is not null as proven, s.sign_in_attempt_id, "
                "s.expires_at - s.created_at as absolute, s.idle_expires_at - s.created_at as idle, "
                "o.last_login_at is not null as stamped "
                "from operator_sessions s join operators o on o.id = s.operator_id"
            )
        )
    ).one()
    assert (session.proven, session.sign_in_attempt_id, session.absolute, session.idle, session.stamped) == (
        True,
        attempt,
        ABSOLUTE,
        IDLE,
        True,
    )

    live = (await ops.execute(RESOLVE, {"token": token_hash(token), "idle": IDLE})).one()
    assert (live.session_id, live.operator_id) == (session.id, operator_id)
    ended = await ops.scalar(text("select end_operator_session(:token)"), {"token": token_hash(token)})
    assert ended is True
    assert (await ops.execute(RESOLVE, {"token": token_hash(token), "idle": IDLE})).one_or_none() is None

    audit = (
        await owner.execute(
            text(
                "select action, actor_type, actor_id, after_image from platform_audit_log "
                "where action in "
                "('operator_sessions.insert', 'operator_sessions.update', 'operators.update') "
                "order by id"
            )
        )
    ).all()
    assert [(row.action, row.actor_type, row.actor_id) for row in audit] == [
        ("operator_sessions.insert", "operator", str(operator_id)),
        ("operators.update", "operator", str(operator_id)),
        ("operator_sessions.update", "operator", str(operator_id)),
    ]
    for row in audit:
        assert not {"token_hash", "password_hash", "email", "display_name"} & set(row.after_image)


async def test_an_operator_cannot_approve_their_own_request_as_the_second_operator(
    settings: Settings, owner: AsyncConnection, ops: AsyncConnection, ops_engine: AsyncEngine
) -> None:
    tenant_id = await add_tenant(owner, await add_cluster(owner), "sunrise-hospitals", status="active")
    requester = await add_operator(owner, "ops-a@slotsense.test", "a long test password 3")
    await add_operator(owner, "ops-b@slotsense.test", "a long test password 4")
    first, second = (
        await signed_in(owner, "ops-a@slotsense.test"),
        await signed_in(owner, "ops-b@slotsense.test"),
    )
    grant_id = await ops.scalar(
        text(
            "select request_operator_access(:session, :tenant, 'Patient cannot see their booking page', "
            "'SUP-1042', null, 'read_only', false)"
        ),
        {"session": first, "tenant": tenant_id},
    )
    assert grant_id is not None
    approve = "select approve_operator_access(:session, :grant, interval '1 hour')"
    assert await refused(ops, approve, {"session": first, "grant": grant_id}) == "42501"
    assert await ops.scalar(text(approve), {"session": second, "grant": grant_id}) == grant_id
    # GET /auth/me lists the approved grant; active_grants reads through the ops pool only.
    store = SqlOperatorSignIn(ops_engine, ops_engine, settings.db_test_platform_schema)
    [grant] = await store.active_grants(requester)
    assert (grant.grant_id, grant.tenant_id, grant.scope) == (grant_id, tenant_id, "read_only")


async def test_five_failures_lock_an_email_whether_or_not_it_is_an_operator(owner: AsyncConnection) -> None:
    key = lock_key(SECRET, "nobody@slotsense.test")
    for _ in range(5):
        begun = (await owner.execute(BEGIN, {"key": key, "email": "nobody@slotsense.test"})).one()
        assert begun.locked_until is None
        assert begun.operator_id is None
    locked = (await owner.execute(BEGIN, {"key": key, "email": "nobody@slotsense.test"})).one()
    assert locked.locked_until is not None
    assert locked.password_hash is None


async def test_p015_round_trips_and_keeps_sessions_a_sign_in_opened(
    settings: Settings, owner: AsyncConnection, platform_engine: AsyncEngine
) -> None:
    await add_operator(owner, "ops-a@slotsense.test", "a long test password 5")
    await signed_in(owner, "ops-a@slotsense.test")
    exists = text("select to_regprocedure('begin_operator_sign_in(bytea, text)') is not null")
    parent = platform_revision("p015_operator_sign_in").down_revision
    assert parent is not None
    try:
        with pytest.raises(subprocess.CalledProcessError):
            run_alembic(settings, "downgrade", parent, history="platform")
        await owner.execute(text("delete from operator_sessions"))
        run_alembic(settings, "downgrade", parent, history="platform")
        await platform_engine.dispose()
        assert await owner.scalar(exists) is False
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        await platform_engine.dispose()
    assert await owner.scalar(exists) is True
