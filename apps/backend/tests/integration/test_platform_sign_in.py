"""Sign-in with a password and an email code on `platform_test` (revision p006; P3-S01-AC1, P3-S02-AC2,
P3-S06, P3-S07-AC1, P2-S02-AC4).

Races and replay are settled in the database, so they are proven there: the try counter, the lock, single use
of a code, one live attempt per identity, and a session only from a finished attempt. Calls run as
clinic_test_app; rows are aged and read as clinic_migrator, the owner.
"""

import asyncio
import uuid
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from .test_platform_identity import (
    ABSOLUTE,
    BEGIN,
    FINISH,
    IDLE,
    LINK,
    OPEN,
    PASSWORD_HASH,
    RESOLVE,
    REVOKE,
    SET_PASSWORD,
    VERIFY,
    AppRole,
    app,
    lock_key,
    new_identity,
    new_session,
    open_attempt,
    owner,
    token_hash,
    two_tenants,
    use_tenant,
)
from .test_platform_schema import sqlstate

__all__ = ["app", "owner"]  # fixtures

RENEW = text("select * from renew_staff_sign_in_code(:attempt, :code)")
SWITCH = text("select switch_staff_session(:old, :id, :user, :new)")
LIST = text("select * from list_staff_sessions(:user)")
DISABLE = text("select disable_staff_identity(:user)")
TENANTS = text("select tenant_id, staff_user_id from list_staff_tenants(:user)")


def finish(attempt: uuid.UUID, user: uuid.UUID, **overrides: object) -> dict[str, object]:
    values = {
        "attempt": attempt,
        "id": uuid.uuid7(),
        "user": user,
        "hash": token_hash(),
        "absolute": ABSOLUTE,
    }
    return values | overrides


async def call(
    app: AppRole, statement: Any, values: Mapping[str, object], tenant: uuid.UUID | None = None
) -> Any:
    """One committed call on its own connection, as each request makes it."""
    async with app.connect(tenant) as conn:
        row = (await conn.execute(statement, values)).first()
        await conn.commit()
    return row


async def add_identity(app: AppRole, tenant_id: uuid.UUID, staff_user_id: uuid.UUID) -> str:
    async with app.connect() as conn:
        email = await new_identity(conn, tenant_id, staff_user_id)
        await conn.commit()
    return email


async def open_for(app: AppRole, email: str, code: bytes) -> uuid.UUID:
    async with app.connect() as conn:
        attempt = await open_attempt(conn, email, code)
        await conn.commit()
    return attempt


async def test_known_and_unknown_emails_lock_alike_on_the_fifth_failure(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P3-S02-AC2 and enumeration: five tries, then the same lock for both; parallel guesses all count."""
    tenant, _ = await two_tenants(owner)
    known = await add_identity(app, tenant, uuid.uuid7())
    await owner.execute(text("delete from staff_sign_in_locks"))
    for email in (known, "nobody@sunrise.example"):
        values: dict[str, object] = {"key": lock_key(email), "email": email}
        tries = await asyncio.gather(*(call(app, BEGIN, values) for _ in range(7)))
        allowed = [row for row in tries if row.locked_until is None]
        assert len(allowed) == 5, email
        assert all((row.password_hash is not None) is (email == known) for row in allowed)
        assert all(row.password_hash is None for row in tries if row.locked_until is not None)
    locks = (
        await owner.execute(
            text("select failures, locked_until - updated_at as length from staff_sign_in_locks")
        )
    ).all()
    assert [tuple(row) for row in locks] == [(5, timedelta(minutes=15))] * 2
    # The lock ends after 15 minutes, and a new count starts.
    await owner.execute(
        text(
            "update staff_sign_in_locks set updated_at = updated_at - interval '16 minutes', "
            "locked_until = locked_until - interval '16 minutes', "
            "window_started_at = window_started_at - interval '16 minutes'"
        )
    )
    again = await call(app, BEGIN, {"key": lock_key(known), "email": known})
    assert (again.locked_until, again.password_hash) == (None, PASSWORD_HASH)
    with pytest.raises(IntegrityError, match="ck_staff_sign_in_locks_locked_until"):
        await owner.execute(text("update staff_sign_in_locks set failures = 5, window_started_at = now()"))


async def test_wrong_passwords_and_wrong_codes_share_one_count(owner: AsyncConnection, app: AppRole) -> None:
    """Knowing the password must not buy endless codes: only a finished sign-in clears the count."""
    tenant, _ = await two_tenants(owner)
    email = await add_identity(app, tenant, uuid.uuid7())
    await owner.execute(text("delete from staff_sign_in_locks"))
    key = lock_key(email)
    for _ in range(2):  # two wrong passwords: nobody calls open_staff_sign_in
        await call(app, BEGIN, {"key": key, "email": email})
    code = token_hash()
    attempt = await open_for(app, email, code)
    wrong = [await call(app, VERIFY, {"attempt": attempt, "code": token_hash()}) for _ in range(3)]
    assert [(row.outcome, row.attempts_left) for row in wrong] == [("wrong", 2), ("wrong", 1), ("wrong", 0)]
    assert wrong[1].locked_until is None
    assert wrong[2].locked_until is not None
    blocked = await call(app, VERIFY, {"attempt": attempt, "code": code})
    assert (blocked.outcome, blocked.subject) == ("locked", None)
    assert (await call(app, BEGIN, {"key": key, "email": email})).password_hash is None


async def test_a_code_works_once_even_for_two_requests_at_the_same_moment(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P3-S01-AC1: of two verifications one wins; of two finishes one gets the session."""
    tenant, other = await two_tenants(owner)
    user, code = uuid.uuid7(), token_hash()
    attempt = await open_for(app, await add_identity(app, tenant, user), code)
    with pytest.raises(DBAPIError) as early:  # the code was not checked yet
        await call(app, FINISH, finish(attempt, user), tenant)
    assert sqlstate(early.value) == "42501"
    rows = await asyncio.gather(*(call(app, VERIFY, {"attempt": attempt, "code": code}) for _ in range(3)))
    assert sorted(row.outcome for row in rows) == ["gone", "gone", "verified"]
    for tenant_id, staff_user in ((other, user), (tenant, uuid.uuid7())):  # somebody else's account
        with pytest.raises(DBAPIError) as caught:
            await call(app, FINISH, finish(attempt, staff_user), tenant_id)
        assert sqlstate(caught.value) == "42501"
    results = await asyncio.gather(
        *(call(app, FINISH, finish(attempt, user), tenant) for _ in range(3)), return_exceptions=True
    )
    failures = [each for each in results if isinstance(each, BaseException)]
    assert [sqlstate(each) for each in failures if isinstance(each, DBAPIError)] == ["42501", "42501"]
    session = (await owner.execute(text("select * from staff_sessions"))).one()
    assert (session.tenant_id, session.staff_user_id, session.auth_method) == (tenant, user, "password_otp")
    assert session.sign_in_attempt_id == attempt
    # The constraints say the same without the functions.
    for change, name in (
        ("sign_in_attempt_id = null", "ck_staff_sessions_sign_in_attempt"),
        ("auth_method = 'password_legacy'", "ck_staff_sessions_sign_in_attempt"),
    ):
        with pytest.raises(IntegrityError, match=name):
            await owner.execute(text(f"update staff_sessions set {change}"))  # noqa: S608  # fixed texts above
    with pytest.raises(IntegrityError, match="ux_staff_sessions_sign_in_attempt"):
        await owner.execute(
            text(
                "insert into staff_sessions (tenant_id, staff_user_id, token_hash, auth_method, mfa_at, "
                "expires_at, sign_in_attempt_id) select tenant_id, staff_user_id, sha256('x'), auth_method, "
                "mfa_at, expires_at, sign_in_attempt_id from staff_sessions"
            )
        )


async def test_one_identity_has_one_live_attempt_and_an_old_code_dies(
    owner: AsyncConnection, app: AppRole
) -> None:
    tenant, _ = await two_tenants(owner)
    email = await add_identity(app, tenant, uuid.uuid7())
    first_code, second_code = token_hash(), token_hash()
    first = await open_for(app, email, first_code)
    second = await open_for(app, email, second_code)
    assert (await call(app, VERIFY, {"attempt": first, "code": first_code})).outcome == "gone"
    with pytest.raises(IntegrityError, match="ux_staff_sign_in_attempts_live"):
        await owner.execute(
            text("update staff_sign_in_attempts set closed_at = null where id = :id"), {"id": first}
        )
    # A new code within 30 seconds is refused; later it replaces the old one, at most three codes in all.
    third_code = token_hash()
    assert (await call(app, RENEW, {"attempt": second, "code": third_code})).outcome == "too_soon"
    age = text(
        "update staff_sign_in_attempts set created_at = created_at - interval '40 seconds', "
        "code_sent_at = code_sent_at - interval '40 seconds', "
        "expires_at = expires_at - interval '40 seconds' where id = :id"
    )
    await owner.execute(age, {"id": second})
    renewed = await call(app, RENEW, {"attempt": second, "code": third_code})
    assert (renewed.outcome, renewed.email) == ("sent", email)
    assert (await call(app, VERIFY, {"attempt": second, "code": second_code})).outcome == "wrong"
    await owner.execute(age, {"id": second})
    assert (await call(app, RENEW, {"attempt": second, "code": third_code})).outcome == "sent"
    await owner.execute(age, {"id": second})
    assert (await call(app, RENEW, {"attempt": second, "code": token_hash()})).outcome == "too_many_codes"
    # Ten minutes after the last code was sent it no longer works.
    await owner.execute(
        text(
            "update staff_sign_in_attempts set created_at = created_at - interval '10 minutes', "
            "code_sent_at = code_sent_at - interval '10 minutes', "
            "expires_at = expires_at - interval '10 minutes' where id = :id"
        ),
        {"id": second},
    )
    assert (await call(app, VERIFY, {"attempt": second, "code": third_code})).outcome == "gone"
    assert (await call(app, VERIFY, {"attempt": uuid.uuid7(), "code": third_code})).outcome == "gone"
    with pytest.raises(IntegrityError, match="ck_staff_sign_in_attempts_expires_at"):
        await owner.execute(
            text("update staff_sign_in_attempts set expires_at = code_sent_at + interval '11 minutes'")
        )


async def test_no_attempt_without_a_begun_sign_in_and_no_more_than_ten_codes(
    owner: AsyncConnection, app: AppRole
) -> None:
    tenant, _ = await two_tenants(owner)
    email = await add_identity(app, tenant, uuid.uuid7())
    identity = await owner.scalar(text("select id from staff_identities"))
    await owner.execute(text("delete from staff_sign_in_locks"))
    values = {"attempt": uuid.uuid7(), "identity": identity, "key": lock_key(email), "code": token_hash()}
    with pytest.raises(DBAPIError) as caught:
        await call(app, OPEN, values)
    assert sqlstate(caught.value) == "42501"
    async with app.connect() as conn:
        for _ in range(10):
            await open_attempt(conn, email, token_hash())
        await conn.execute(BEGIN, {"key": lock_key(email), "email": email})
        refused = (await conn.execute(OPEN, values)).one()
        await conn.commit()
    assert (refused.outcome, refused.expires_at) == ("too_many_codes", None)


async def test_a_switch_moves_the_session_once_and_never_lengthens_it(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P2-S02-AC4: a new session in the other hospital of the same person, with the same expiry."""
    tenant_a, tenant_b = await two_tenants(owner)
    user_a, user_b, stranger = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    digest = token_hash()
    async with app.connect() as conn:
        await new_session(conn, tenant_a, user_a, digest)
        await use_tenant(conn, tenant_b)
        await conn.execute(LINK, {"user": user_b, "email": f"{user_a.hex}@sunrise.example"})
        await conn.execute(LINK, {"user": stranger, "email": "stranger@sunrise.example"})
        await conn.commit()
    expires_at = await owner.scalar(text("select expires_at from staff_sessions"))
    async with app.connect(tenant_a) as conn:
        hospitals = (await conn.execute(TENANTS, {"user": user_a})).all()
        assert {tuple(row) for row in hospitals} == {(tenant_a, user_a), (tenant_b, user_b)}
        assert (await conn.execute(TENANTS, {"user": user_b})).all() == []  # an account of the other hospital
    with pytest.raises(DBAPIError) as caught:  # another person's account in that hospital
        await call(
            app, SWITCH, {"old": digest, "id": uuid.uuid7(), "user": stranger, "new": token_hash()}, tenant_b
        )
    assert sqlstate(caught.value) == "42501"
    results = await asyncio.gather(
        *(
            call(
                app,
                SWITCH,
                {"old": digest, "id": uuid.uuid7(), "user": user_b, "new": token_hash()},
                tenant_b,
            )
            for _ in range(2)
        ),
        return_exceptions=True,
    )
    assert [sqlstate(each) for each in results if isinstance(each, DBAPIError)] == ["42501"]
    rows = (await owner.execute(text("select * from staff_sessions order by created_at, id"))).all()
    old, new = sorted(rows, key=lambda row: row.revoked_at is None)
    assert (old.revoke_reason, new.switched_from_id) == ("tenant_switched", old.id)
    assert (new.tenant_id, new.staff_user_id, new.expires_at) == (tenant_b, user_b, expires_at)
    assert (new.mfa_at, new.sign_in_attempt_id) == (old.mfa_at, old.sign_in_attempt_id)
    gone = await call(app, RESOLVE, {"hash": digest, "idle": IDLE, "touch": None})
    assert gone is None


async def test_sessions_are_listed_and_ended_within_the_callers_tenant_only(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P3-S06-AC1 and AC4; a role change also ends a sign-in that has not finished (AC3)."""
    tenant_a, tenant_b = await two_tenants(owner)
    user = uuid.uuid7()
    code = token_hash()
    async with app.connect() as conn:
        session = await new_session(conn, tenant_a, user, token_hash())
        attempt = await open_attempt(conn, f"{user.hex}@sunrise.example", code)
        await conn.commit()
    async with app.connect(tenant_a) as conn:
        [row] = (await conn.execute(LIST, {"user": user})).all()
        assert (row.session_id, row.user_agent, "token_hash" in row._mapping) == (session, "pytest", False)
    async with app.connect(tenant_b) as conn:
        assert (await conn.execute(LIST, {"user": user})).all() == []
    async with app.connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(LIST, {"user": user})
        assert sqlstate(caught.value) == "42501"
    revoked = {"user": user, "session": None, "reason": "role_changed"}
    assert (await call(app, REVOKE, revoked, tenant_b))[0] == 0
    assert (await call(app, REVOKE, revoked, tenant_a))[0] == 1
    assert (await call(app, VERIFY, {"attempt": attempt, "code": code})).outcome == "gone"


async def test_offboarding_ends_the_link_and_the_identity_only_when_no_hospital_is_left(
    owner: AsyncConnection, app: AppRole
) -> None:
    """P3-S07-AC1: the person cannot sign in here again; their other hospital keeps working."""
    tenant_a, tenant_b = await two_tenants(owner)
    user_a, user_b, code = uuid.uuid7(), uuid.uuid7(), token_hash()
    email = await add_identity(app, tenant_a, user_a)
    await call(app, LINK, {"user": user_b, "email": email}, tenant_b)
    attempt = await open_for(app, email, code)
    assert (await call(app, VERIFY, {"attempt": attempt, "code": code})).outcome == "verified"
    assert (await call(app, DISABLE, {"user": user_a}, tenant_a))[0] is False
    with pytest.raises(DBAPIError) as caught:  # verified before the offboarding, finished after it
        await call(app, FINISH, finish(attempt, user_a), tenant_a)
    assert sqlstate(caught.value) == "42501"
    assert (await call(app, BEGIN, {"key": lock_key(email), "email": email})).password_hash is not None
    assert (await call(app, DISABLE, {"user": user_b}, tenant_b))[0] is True
    assert (await call(app, BEGIN, {"key": lock_key(email), "email": email})).password_hash is None
    left = (await owner.execute(text("select status, password_hash from staff_identities"))).one()
    assert tuple(left) == ("disabled", None)


async def test_a_new_password_ends_every_session_of_the_person(owner: AsyncConnection, app: AppRole) -> None:
    tenant_a, tenant_b = await two_tenants(owner)
    user = uuid.uuid7()
    async with app.connect() as conn:
        await new_session(conn, tenant_a, user, token_hash())
        await conn.commit()
    with pytest.raises(DBAPIError) as caught:  # an account of another hospital has no identity here
        await call(app, SET_PASSWORD, {"user": user, "hash": PASSWORD_HASH}, tenant_b)
    assert sqlstate(caught.value) == "42501"
    for bad in ("not-a-hash", None):
        with pytest.raises(DBAPIError) as caught:
            await call(app, SET_PASSWORD, {"user": user, "hash": bad}, tenant_a)
        assert sqlstate(caught.value) == "22023"
        assert "@sunrise" not in str(caught.value)
    assert (await call(app, SET_PASSWORD, {"user": user, "hash": PASSWORD_HASH}, tenant_a))[0] == 1
    assert await owner.scalar(text("select revoke_reason from staff_sessions")) == "password_changed"


async def test_one_email_links_to_one_account_per_hospital(owner: AsyncConnection, app: AppRole) -> None:
    tenant, _ = await two_tenants(owner)
    user = uuid.uuid7()
    email = await add_identity(app, tenant, user)
    subject = (await call(app, LINK, {"user": user, "email": email}, tenant))[0]
    assert subject.startswith("local:")
    for values, code in (
        ({"user": uuid.uuid7(), "email": email}, "23505"),
        ({"user": user, "email": "second@sunrise.example"}, "23505"),
        ({"user": user, "email": "Upper@sunrise.example"}, "22023"),
    ):
        with pytest.raises(DBAPIError) as caught:
            await call(app, LINK, dict(values), tenant)
        assert sqlstate(caught.value) == code
        assert "sunrise.example" not in str(caught.value.orig)
