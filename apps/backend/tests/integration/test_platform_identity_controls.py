"""Security-review controls of platform revision p002 on `platform_test` (P3-S01-T02, P3-S08; data LLD 3.2,
3.3; controls CTL-09 and CTL-14; decision D-69).

Operators hold a Cognito subject or a local argon2id password hash that only the ops role reads. An
operator acts only through a definer function given the hash of a live session of theirs with MFA; no
runtime role reads those hashes. An access grant is requested by the operator of the session, approved or
rejected by another operator, frozen once decided, audited without free text, and approved for the tenant
only through record_tenant_access_approval. Session functions refuse limits beyond the policy and check every
argument before writing; revoked sessions and disabled links stay so. Login states are bound to the browser
and consumed once; one email domain leads to one identity provider. Rows are arranged as clinic_migrator,
the owner, standing in for an operator where a test writes directly; the ops role has no login in the test
sets, so its privileges are read from the catalog.
"""

import hashlib
import secrets
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import SchemaSet, Settings
from clinic.shared.passwords import hash_password

from .test_platform_identity import (
    BIND,
    CONSUME,
    IDLE,
    LOGIN_STATE,
    NO_SESSION,
    RESOLVE,
    REVOKE,
    TOUCH_AFTER,
    AppRole,
    acting_as,
    add_operator,
    approve_grant,
    link_identity,
    login_state,
    new_session,
    request_grant,
    sign_in,
    token_hash,
    two_tenants,
)
from .test_platform_schema import TENANT_1_ID, add_cluster, add_tenant, on_schema, sqlstate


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


async def column_readers(
    platform_engine: AsyncEngine,
    settings: Settings,
    roles: SchemaSet,
    table: str,
    column: str,
    privilege: str,
) -> set[str]:
    """The runtime roles holding `privilege` on one column, by table or column grant."""
    runtime = [roles.app_role, roles.gateway_role, roles.maintenance_role, roles.platform_ops_role]
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select r from unnest(cast(:roles as text[])) r where has_column_privilege("
                "r, format('%I.%I', cast(:schema as text), cast(:table as text)), cast(:column as text), "
                "cast(:privilege as text))"
            ),
            {
                "roles": runtime,
                "schema": settings.db_test_platform_schema,
                "table": table,
                "column": column,
                "privilege": privilege,
            },
        )
        return set(rows.scalars())


OPERATOR = text(
    "insert into operators (id, cognito_sub, password_hash, email, display_name, role) "
    "values (:id, :sub, :hash, :email, 'Meera Iyer', 'support')"
)


async def test_an_operator_signs_in_with_cognito_or_a_local_password_never_neither(
    owner: AsyncConnection, app: AppRole, settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    """D-69: Phase 2 runs locally, so an operator may hold only a password hash in the Phase 1 scheme."""
    local_hash = await hash_password(secrets.token_urlsafe(16))
    operator = {"id": uuid.uuid7(), "sub": None, "hash": local_hash, "email": "meera@slotsense.example"}
    await owner.execute(OPERATOR, operator)
    with pytest.raises(IntegrityError, match="ck_operators_credential"):
        await owner.execute(
            OPERATOR, operator | {"id": uuid.uuid7(), "hash": None, "email": "no@slotsense.example"}
        )
    for malformed in (
        "a-plain-password",
        "$2b$12$" + "a" * 53,
        local_hash.replace("$argon2id$", "$argon2i$"),
    ):
        with pytest.raises(IntegrityError, match="ck_operators_password_hash"):
            await owner.execute(
                OPERATOR, operator | {"id": uuid.uuid7(), "hash": malformed, "email": "x@slotsense.example"}
            )
    second_local = await hash_password(secrets.token_urlsafe(16))
    await owner.execute(
        OPERATOR, operator | {"id": uuid.uuid7(), "hash": second_local, "email": "ravi@slotsense.example"}
    )
    cognito = {"id": uuid.uuid7(), "sub": "sub-ops-1", "hash": None, "email": "lata@slotsense.example"}
    await owner.execute(OPERATOR, cognito)
    with pytest.raises(IntegrityError, match="uq_operators_cognito_sub"):
        await owner.execute(OPERATOR, cognito | {"id": uuid.uuid7(), "email": "lata.two@slotsense.example"})
    with pytest.raises(IntegrityError, match="ux_operators_email"):
        await owner.execute(
            OPERATOR, cognito | {"id": uuid.uuid7(), "sub": "sub-ops-2", "email": "MEERA@SlotSense.example"}
        )
    async with app.connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(text("select password_hash from operators"))
        assert sqlstate(caught.value) == "42501"
    readers = await column_readers(platform_engine, settings, roles, "operators", "password_hash", "SELECT")
    assert readers == set()


GRANT_ROW = text("select * from operator_access_grants where id = :id")
REQUEST_AS = text(
    "insert into operator_access_grants (tenant_id, operator_id, reason, ticket_ref, scope, status, "
    "created_at) "
    "values (:tenant, :operator, 'Investigate the reminder failures reported on the ticket', 'SUP-1', "
    "'read_only', :status, now() - interval '3 days')"
)


async def test_an_access_request_comes_from_the_operator_of_the_session(owner: AsyncConnection) -> None:
    """P3-S08-AC2: the operator who needs access asks for it. Through the function the request records the
    operator of the presented session; a direct write as the owner needs the acting operator."""
    tenant_a, _ = await two_tenants(owner)
    asker, other = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    request = {"tenant": tenant_a, "operator": asker, "status": "requested"}
    with pytest.raises(DBAPIError) as caught:
        await owner.execute(REQUEST_AS, request)
    assert sqlstate(caught.value) == "42501"
    async with acting_as(owner, other):
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(REQUEST_AS, request)
        assert sqlstate(caught.value) == "42501"
    async with acting_as(owner, asker):
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(REQUEST_AS, request | {"status": "active"})
        assert sqlstate(caught.value) == "42501"
        await owner.execute(REQUEST_AS, request)
    await request_grant(owner, tenant_a, other)
    await owner.execute(text("update operators set status = 'disabled' where id = :id"), {"id": other})
    with pytest.raises(DBAPIError) as caught:
        await request_grant(owner, tenant_a, other)
    assert (sqlstate(caught.value), NO_SESSION in str(caught.value)) == ("42501", True)
    rows = (
        await owner.execute(
            text(
                "select operator_id, status, created_at > now() - interval '1 minute' as fresh "
                "from operator_access_grants order by created_at"
            )
        )
    ).all()
    assert [tuple(row) for row in rows] == [(asker, "requested", True), (other, "requested", True)]


APPROVE_ONLY = text("update operator_access_grants set status = 'approved' where id = :id")
APPROVE_NAMING = text(
    "update operator_access_grants set status = 'approved', approved_by_operator_id = :named, "
    "starts_at = now(), expires_at = now() + interval '1 hour' where id = :id"
)


async def test_a_second_operator_approves_and_the_session_records_who(owner: AsyncConnection) -> None:
    """CTL-14 and P3-S08: self-approval is segregation_of_duties. The function records the operator of the
    session as the approver; a direct write as the owner records the acting operator, never a named one."""
    tenant_a, _ = await two_tenants(owner)
    asker, approver = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    bystander = await add_operator(owner, "john")
    grant_id = await request_grant(owner, tenant_a, asker)
    with pytest.raises(DBAPIError) as caught:
        await approve_grant(owner, grant_id, asker)
    assert (sqlstate(caught.value), "segregation_of_duties" in str(caught.value)) == ("42501", True)
    async with acting_as(owner, approver):
        with pytest.raises(IntegrityError, match="ck_operator_access_grants_active"):
            await owner.execute(APPROVE_ONLY, {"id": grant_id})
        await owner.execute(APPROVE_NAMING, {"id": grant_id, "named": bystander})
    row = (await owner.execute(GRANT_ROW, {"id": grant_id})).one()
    assert (row.status, row.approved_by_operator_id, row.version) == ("approved", approver, 2)
    assert row.approved_at is not None
    second = await request_grant(owner, tenant_a, asker)
    assert await approve_grant(owner, second, approver) == second
    row = (await owner.execute(GRANT_ROW, {"id": second})).one()
    assert (row.status, row.approved_by_operator_id) == ("approved", approver)


FROZEN_CHANGES = (
    ("update operator_access_grants set scope = 'support_write' where id = :id", False),
    ("update operator_access_grants set reason = 'Another reason that is long enough' where id = :id", False),
    ("update operator_access_grants set expires_at = expires_at - interval '1 minute' where id = :id", False),
    ("update operator_access_grants set tenant_approval_required = true where id = :id", False),
    ("update operator_access_grants set operator_id = :other where id = :id", True),
    ("update operator_access_grants set approved_by_operator_id = :other where id = :id", True),
    ("update operator_access_grants set status = 'requested' where id = :id", False),
)


async def test_a_decided_grant_keeps_its_terms_and_moves_forward_only(owner: AsyncConnection) -> None:
    tenant_a, _ = await two_tenants(owner)
    asker, approver = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    bystander = await add_operator(owner, "john")
    grant_id = await request_grant(owner, tenant_a, asker)
    await approve_grant(owner, grant_id, approver)
    async with acting_as(owner, approver):
        for statement, needs_other in FROZEN_CHANGES:
            parameters = {"id": grant_id, "other": bystander} if needs_other else {"id": grant_id}
            with pytest.raises(DBAPIError) as caught:
                await owner.execute(text(statement), parameters)
            assert sqlstate(caught.value) == "42501", statement
        await owner.execute(
            text("update operator_access_grants set status = 'active' where id = :id"), {"id": grant_id}
        )
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(APPROVE_ONLY, {"id": grant_id})
        assert sqlstate(caught.value) == "42501"
        await owner.execute(
            text(
                "update operator_access_grants set status = 'revoked', revoke_reason = 'Done' where id = :id"
            ),
            {"id": grant_id},
        )
        for statement in (
            "update operator_access_grants set status = 'active', revoked_at = null, revoked_by = null "
            "where id = :id",
            "update operator_access_grants set revoke_reason = 'Changed later' where id = :id",
        ):
            with pytest.raises(DBAPIError) as caught:
                await owner.execute(text(statement), {"id": grant_id})
            assert sqlstate(caught.value) == "42501", statement
    row = (await owner.execute(GRANT_ROW, {"id": grant_id})).one()
    assert (row.status, row.revoked_by, row.revoke_reason) == ("revoked", approver, "Done")
    assert row.revoked_at is not None


async def test_a_grant_starts_before_and_expires_after_its_end_time(owner: AsyncConnection) -> None:
    """P3-S08: a grant past its window cannot start, and expires only once the window has ended."""
    tenant_a, _ = await two_tenants(owner)
    asker, approver = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    lapsed, current = await request_grant(owner, tenant_a, asker), await request_grant(owner, tenant_a, asker)
    status = text("update operator_access_grants set status = cast(:status as text) where id = :id")
    async with acting_as(owner, approver):
        await owner.execute(
            text(
                "update operator_access_grants set status = 'approved', starts_at = now() - interval '2 "
                "hours', "
                "expires_at = now() - interval '1 minute' where id = :id"
            ),
            {"id": lapsed},
        )
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(status, {"id": lapsed, "status": "active"})
        assert sqlstate(caught.value) == "42501"
        await owner.execute(status, {"id": lapsed, "status": "expired"})
    await approve_grant(owner, current, approver)
    async with acting_as(owner, approver):
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(status, {"id": current, "status": "expired"})
        assert sqlstate(caught.value) == "42501"


async def test_a_live_grant_is_revoked_not_deleted(owner: AsyncConnection) -> None:
    tenant_a, _ = await two_tenants(owner)
    asker, approver = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    requested, approved = (
        await request_grant(owner, tenant_a, asker),
        await request_grant(owner, tenant_a, asker),
    )
    await approve_grant(owner, approved, approver)
    delete = text("delete from operator_access_grants where id = :id")
    for status in ("approved", "active"):
        if status == "active":
            async with acting_as(owner, approver):
                await owner.execute(
                    text("update operator_access_grants set status = 'active' where id = :id"),
                    {"id": approved},
                )
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(delete, {"id": approved})
        assert sqlstate(caught.value) == "42501", status
    assert (await owner.execute(delete, {"id": requested})).rowcount == 1


APPROVE_AS_TENANT = text("select record_tenant_access_approval(:grant, :session)")


async def test_the_tenant_approves_only_through_a_live_staff_session_of_its_own(
    owner: AsyncConnection, app: AppRole, settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    """P3-S08-AC5: write scope needs the tenant's chain admin, taken from the session, never from a column."""
    tenant_a, tenant_b = await two_tenants(owner)
    asker, approver = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    write = await request_grant(owner, tenant_a, asker, scope="support_write")
    await approve_grant(owner, write, approver)
    admin, digest, other_digest, idle_digest = uuid.uuid7(), token_hash(), token_hash(), token_hash()
    async with app.connect() as conn:
        await new_session(conn, tenant_a, admin, digest)
        await new_session(conn, tenant_b, uuid.uuid7(), other_digest)
        idle_session = await new_session(conn, tenant_a, uuid.uuid7(), idle_digest)
        await conn.commit()
    await owner.execute(
        text("update staff_sessions set last_seen_at = now() - interval '61 minutes' where id = :id"),
        {"id": idle_session},
    )
    for tenant, session in ((None, digest), (tenant_a, other_digest), (tenant_a, idle_digest)):
        async with app.connect(tenant) as conn:
            with pytest.raises(DBAPIError) as caught:
                await conn.scalar(APPROVE_AS_TENANT, {"grant": write, "session": session})
            assert sqlstate(caught.value) == "42501", (tenant, session)
    async with app.connect(tenant_b) as conn:
        assert await conn.scalar(APPROVE_AS_TENANT, {"grant": write, "session": other_digest}) == 0
        await conn.commit()
    async with app.connect(tenant_a) as conn:
        # A setting names no one: the definer function clears it, so the audit records the system.
        await conn.execute(
            text("select set_config('slotsense.acting_operator_id', :operator, true)"),
            {"operator": str(approver)},
        )
        assert await conn.scalar(APPROVE_AS_TENANT, {"grant": write, "session": digest}) == 1
        assert await conn.scalar(APPROVE_AS_TENANT, {"grant": write, "session": digest}) == 0
        await conn.commit()
    row = (await owner.execute(GRANT_ROW, {"id": write})).one()
    assert (row.tenant_approved_by, row.tenant_approved_at is not None) == (admin, True)
    audited = (
        await owner.execute(
            text(
                "select actor_type, actor_id from platform_audit_log "
                "where action = 'operator_access_grants.update' "
                "and after_image ->> 'tenant_approved_by' is not null "
                "and before_image ->> 'tenant_approved_by' is null"
            )
        )
    ).all()
    assert [row.actor_type for row in audited] == ["system"]
    assert audited[0].actor_id != str(approver)
    async with acting_as(owner, approver):
        await owner.execute(
            text("update operator_access_grants set status = 'active' where id = :id"), {"id": write}
        )
    for column in ("tenant_approved_by", "tenant_approved_at", "approved_by_operator_id", "revoked_by"):
        writers = await column_readers(
            platform_engine, settings, roles, "operator_access_grants", column, "UPDATE"
        )
        assert writers == set(), column


async def test_every_grant_change_is_audited_with_values_but_no_free_text(owner: AsyncConnection) -> None:
    """P3-S08 and data LLD 3.2: who changed what, with before and after values; reasons stay in the row."""
    tenant_a, _ = await two_tenants(owner)
    asker, approver = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    grant_id = await request_grant(owner, tenant_a, asker)
    withdrawn = await request_grant(owner, tenant_a, asker)
    await approve_grant(owner, grant_id, approver)
    async with acting_as(owner, approver):
        await owner.execute(
            text(
                "update operator_access_grants set status = 'revoked', "
                "revoke_reason = 'Closed by the hospital admin' where id = :id"
            ),
            {"id": grant_id},
        )
    await owner.execute(text("delete from operator_access_grants where id = :id"), {"id": withdrawn})
    rows = (
        await owner.execute(
            text(
                "select actor_type, actor_id, tenant_id, action, target_type, target_id, before_image, "
                "after_image, "
                "before_hash is not distinct from sha256(convert_to(before_image::text, 'UTF8')) "
                "and after_hash is not distinct from sha256(convert_to(after_image::text, 'UTF8')) as "
                "hashed, "
                "coalesce(cast(before_image as text), '') || coalesce(cast(after_image as text), '') as "
                "images "
                "from platform_audit_log order by id"
            ).columns(before_image=JSONB, after_image=JSONB)
        )
    ).all()
    assert [(row.action, row.actor_type, row.actor_id, row.target_id) for row in rows] == [
        ("operator_access_grants.insert", "operator", str(asker), str(grant_id)),
        ("operator_access_grants.insert", "operator", str(asker), str(withdrawn)),
        ("operator_access_grants.update", "operator", str(approver), str(grant_id)),
        ("operator_access_grants.update", "operator", str(approver), str(grant_id)),
        ("operator_access_grants.delete", "system", "clinic_migrator", str(withdrawn)),
    ]
    assert all(row.tenant_id == tenant_a and row.target_type == "operator_access_grant" for row in rows)
    assert all(row.hashed for row in rows)
    insert, _, approval, revocation, deletion = rows
    assert (insert.before_image, insert.after_image["status"]) == (None, "requested")
    assert (approval.before_image["status"], approval.after_image["status"]) == ("requested", "approved")
    assert approval.after_image["approved_by_operator_id"] == str(approver)
    assert revocation.after_image["revoked_by"] == str(approver)
    assert (deletion.before_image["status"], deletion.after_image) == ("requested", None)
    for row in rows:
        assert "reminder failures" not in row.images
        assert "hospital admin" not in row.images
        assert {"reason", "revoke_reason"}.isdisjoint((row.before_image or {}) | (row.after_image or {}))


REQUEST_ACCESS = text(
    "select request_operator_access(:session, :tenant, :reason, :ticket, null, :scope, :required)"
)
APPROVE_ACCESS = text("select approve_operator_access(:session, :id, interval '1 hour')")
REJECT_ACCESS = text("select reject_operator_access(:session, :id)")
REVOKE_ACCESS = text("select revoke_operator_access(:session, :id, :reason)")
RESOLVE_OPERATOR = text("select * from resolve_operator_session(:hash, :idle)")
# A session past its absolute limit, past its idle limit, revoked, and one whose MFA is not yet proven.
STALE_SESSIONS = (
    "update operator_sessions set expires_at = created_at + interval '1 microsecond', "
    "idle_expires_at = created_at + interval '1 microsecond' where token_hash = :hash",
    "update operator_sessions set idle_expires_at = created_at + interval '1 microsecond' "
    "where token_hash = :hash",
    "update operator_sessions set revoked_at = now() where token_hash = :hash",
    "update operator_sessions set mfa_at = now() + interval '5 minutes' where token_hash = :hash",
)
# Every operator-acting function, with arguments that would otherwise pass.
OPERATOR_FUNCTIONS = (
    "select request_operator_access(:session, :tenant, 'Investigate the reminder failures reported', "
    "'SUP-1', null, 'read_only', false)",
    "select approve_operator_access(:session, :id, interval '1 hour')",
    "select reject_operator_access(:session, :id)",
    "select revoke_operator_access(:session, :id, 'Closed by the hospital admin')",
    "select request_channel_route_change(:session, 'whatsapp', '1234567890', :tenant, null, null)",
    "select approve_channel_route_change(:session, :id)",
    "select request_entitlement_override(:session, :tenant, 'F10.regional', true, null, "
    "'Extra languages add-on, order 2027-114')",
    "select approve_entitlement_override(:session, :id)",
    "select withdraw_entitlement_request(:session, :id)",
)
GRANT_REQUEST: dict[str, object] = {
    "reason": "Investigate the reminder failures reported on the ticket",
    "ticket": "SUP-2027-000042",
    "scope": "read_only",
    "required": False,
}


async def test_an_operator_acts_only_from_a_live_session_with_mfa(owner: AsyncConnection) -> None:
    """Review follow-up: the acting operator is the one whose live session hash is presented. A missing,
    malformed, unknown, expired, idle, revoked or MFA-less session, and a disabled operator's, all get one
    refusal that says nothing about which hashes exist."""
    tenant_a, _ = await two_tenants(owner)
    asker, approver = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    leaver = await add_operator(owner, "john")
    grant_id = await request_grant(owner, tenant_a, asker)
    refused: list[bytes | None] = [None, b"too-short", token_hash()]
    for statement in STALE_SESSIONS:
        stale = await sign_in(owner, approver)
        await owner.execute(text(statement), {"hash": stale})
        refused.append(stale)
    refused.append(await sign_in(owner, leaver))
    await owner.execute(text("update operators set status = 'disabled' where id = :id"), {"id": leaver})
    for digest in refused:
        with pytest.raises(DBAPIError) as caught:
            await owner.scalar(APPROVE_ACCESS, {"session": digest, "id": grant_id})
        assert (sqlstate(caught.value), NO_SESSION in str(caught.value)) == ("42501", True), digest
    # A session without MFA evidence cannot exist at all.
    with pytest.raises(IntegrityError, match="mfa_at"):
        await owner.execute(
            text(
                "insert into operator_sessions (operator_id, token_hash, expires_at, idle_expires_at) "
                "values (:operator, :hash, now() + interval '1 hour', now() + interval '15 minutes')"
            ),
            {"operator": approver, "hash": token_hash()},
        )
    assert (await owner.execute(GRANT_ROW, {"id": grant_id})).one().status == "requested"
    assert await owner.scalar(
        APPROVE_ACCESS, {"session": await sign_in(owner, approver), "id": grant_id}
    ) == (grant_id)


async def test_every_operator_function_refuses_a_forged_session(owner: AsyncConnection) -> None:
    """Review follow-up: grant, route and override functions all take the operator from the session only; an
    acting-operator setting made by the caller names no one."""
    tenant_a, _ = await two_tenants(owner)
    asha = await add_operator(owner, "asha")
    values: dict[str, object] = {"tenant": tenant_a, "id": uuid.uuid7()}
    async with acting_as(owner, asha):
        for statement in OPERATOR_FUNCTIONS:
            parameters = {key: value for key, value in values.items() if f":{key}" in statement}
            with pytest.raises(DBAPIError) as caught:
                await owner.execute(text(statement), parameters | {"session": token_hash()})
            assert (sqlstate(caught.value), NO_SESSION in str(caught.value)) == ("42501", True), statement


async def test_two_operators_decide_a_grant_but_one_operator_never_with_two_sessions(
    owner: AsyncConnection,
) -> None:
    """CTL-14: another session of the requester is still the requester. Another operator's session approves
    or rejects; any operator's session revokes; each decision records the operator of the session."""
    tenant_a, _ = await two_tenants(owner)
    asha, ravi = await add_operator(owner, "asha"), await add_operator(owner, "ravi")
    first, second, ravis = await sign_in(owner, asha), await sign_in(owner, asha), await sign_in(owner, ravi)
    request = GRANT_REQUEST | {"tenant": tenant_a, "session": first}
    approved = await owner.scalar(REQUEST_ACCESS, request)
    rejected = await owner.scalar(REQUEST_ACCESS, request)
    for statement in (APPROVE_ACCESS, REJECT_ACCESS):
        with pytest.raises(DBAPIError) as caught:
            await owner.scalar(statement, {"session": second, "id": approved})
        assert (sqlstate(caught.value), "segregation_of_duties" in str(caught.value)) == ("42501", True)
    assert await owner.scalar(APPROVE_ACCESS, {"session": ravis, "id": approved}) == approved
    assert await owner.scalar(APPROVE_ACCESS, {"session": ravis, "id": approved}) is None
    assert await owner.scalar(REJECT_ACCESS, {"session": ravis, "id": rejected}) == rejected
    assert await owner.scalar(REJECT_ACCESS, {"session": ravis, "id": rejected}) is None
    for reason in (None, "", "x" * 501):
        with pytest.raises(DBAPIError) as caught:
            await owner.scalar(REVOKE_ACCESS, {"session": second, "id": approved, "reason": reason})
        assert sqlstate(caught.value) == "22023", reason
    revoke = {"session": second, "id": approved, "reason": "Finished early"}
    assert await owner.scalar(REVOKE_ACCESS, revoke) == approved
    assert await owner.scalar(REVOKE_ACCESS, revoke) is None
    rows = await owner.execute(
        text(
            "select id, operator_id, status, approved_by_operator_id, revoked_by, revoke_reason "
            "from operator_access_grants"
        )
    )
    assert {row.id: tuple(row)[1:] for row in rows} == {
        approved: (asha, "revoked", ravi, asha, "Finished early"),
        rejected: (asha, "rejected", None, None, None),
    }


async def test_an_access_request_checks_its_arguments_before_it_writes(owner: AsyncConnection) -> None:
    tenant_a, _ = await two_tenants(owner)
    valid = GRANT_REQUEST | {
        "tenant": tenant_a,
        "session": await sign_in(owner, await add_operator(owner, "asha")),
    }
    changes: list[dict[str, object]] = [
        {"tenant": None}, {"tenant": uuid.uuid7()}, {"reason": None}, {"reason": "too short"},
        {"reason": "x" * 501}, {"ticket": None}, {"ticket": ""}, {"ticket": "S" * 65}, {"scope": "admin"},
        {"scope": None}, {"required": None},
    ]  # fmt: skip
    for change in changes:
        with pytest.raises(DBAPIError) as caught:
            await owner.scalar(REQUEST_ACCESS, valid | change)
        assert sqlstate(caught.value) == "22023", change
        assert "Failing row" not in str(caught.value)
    assert await owner.scalar(text("select count(*) from operator_access_grants")) == 0


async def test_the_ops_api_resolves_a_session_by_its_hash_and_reads_no_hashes(
    owner: AsyncConnection, settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    """Review follow-up: no runtime role reads token_hash, so the ops API finds and touches a session through
    resolve_operator_session, at most 15 minutes idle (frontend LLD 13.6, Proposed)."""
    meera, leaver = await add_operator(owner, "meera"), await add_operator(owner, "john")
    live, revoked, left = (
        await sign_in(owner, meera),
        await sign_in(owner, meera),
        await sign_in(owner, leaver),
    )
    await owner.execute(
        text("update operator_sessions set revoked_at = now() where token_hash = :hash"), {"hash": revoked}
    )
    await owner.execute(text("update operators set status = 'disabled' where id = :id"), {"id": leaver})
    row = (await owner.execute(RESOLVE_OPERATOR, {"hash": live, "idle": timedelta(minutes=10)})).one()
    assert row.operator_id == meera
    touched = (
        await owner.execute(
            text(
                "select last_seen_at > created_at as seen, idle_expires_at <= now() + interval '10 minutes' "
                "as idle from operator_sessions where token_hash = :hash"
            ),
            {"hash": live},
        )
    ).one()
    assert (touched.seen, touched.idle) == (True, True)
    for digest in (revoked, left, token_hash(), b"short", None):
        assert (
            await owner.execute(RESOLVE_OPERATOR, {"hash": digest, "idle": timedelta(minutes=15)})
        ).all() == []
    for limit in (timedelta(minutes=16), timedelta(0), None):
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(RESOLVE_OPERATOR, {"hash": live, "idle": limit})
        assert sqlstate(caught.value) == "22023", limit
    readers = await column_readers(
        platform_engine, settings, roles, "operator_sessions", "token_hash", "SELECT"
    )
    assert readers == set()


async def test_resolve_refuses_limits_beyond_the_session_policy(owner: AsyncConnection, app: AppRole) -> None:
    """P3-S01-AC3: at most 60 minutes idle; the touch interval sits between zero and the idle limit."""
    tenant_a, _ = await two_tenants(owner)
    digest = token_hash()
    async with app.connect() as conn:
        await new_session(conn, tenant_a, uuid.uuid7(), digest)
        await conn.commit()
    over = timedelta(minutes=61)
    for idle, touch in ((over, None), (timedelta(0), None), (IDLE, timedelta(0)), (IDLE, IDLE), (IDLE, over)):
        async with app.connect() as conn:
            with pytest.raises(DBAPIError) as caught:
                await conn.execute(RESOLVE, {"hash": digest, "idle": idle, "touch": touch})
            assert sqlstate(caught.value) == "22023", (idle, touch)
    async with app.connect() as conn:
        assert (
            len((await conn.execute(RESOLVE, {"hash": digest, "idle": IDLE, "touch": TOUCH_AFTER})).all())
            == 1
        )


CREATE_WITH = text(
    "select create_staff_session(:id, :tenant, :user, :sub, :method, :hash, now() - cast(:mfa_age as "
    "interval), "
    "null, :absolute, null, 'pytest')"
)


def session_arguments(tenant_id: uuid.UUID | None, **overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "id": uuid.uuid7(),
        "tenant": tenant_id,
        "user": uuid.uuid7(),
        "sub": None,
        "method": "password_otp",
        "hash": token_hash(),
        "mfa_age": timedelta(seconds=5),
        "absolute": timedelta(hours=12),
    }
    return values | overrides


async def test_create_checks_every_argument_before_it_writes(owner: AsyncConnection, app: AppRole) -> None:
    """Review M3 and M5: fixed-message refusals, so no error quotes a row; tenant and method rules hold."""
    tenant_a, _ = await two_tenants(owner)
    cluster = await add_cluster(owner, "shared-2")
    closed = await add_tenant(owner, cluster, "night-clinic", status="closed")
    await owner.execute(
        text(
            "insert into tenants (id, slug, legal_name, display_name, db_cluster_id, kms_key_arn) "
            "values (:id, 'phase-one-clinic', 'Phase One Clinic Pvt Ltd', 'Phase One Clinic', :cluster, "
            "'local:key-file')"
        ),
        {"id": TENANT_1_ID, "cluster": cluster},
    )
    await owner.execute(text("update tenants set status = 'active' where id = :id"), {"id": TENANT_1_ID})
    invalid = (
        {"method": "sms_otp"},
        {"hash": token_hash()[:31]},
        {"sub": "sub-1"},
        {"method": "cognito"},
        {"method": "cognito", "sub": ""},
        {"mfa_age": None},
        {"mfa_age": timedelta(minutes=-5)},
        {"absolute": timedelta(hours=12, seconds=1)},
        {"absolute": timedelta(0)},
        {"tenant": None},
    )
    refused: tuple[dict[str, object], ...] = (
        {"tenant": closed},
        {"tenant": uuid.uuid7()},
        {"method": "password_legacy", "mfa_age": None},
        # p006: an email-code session comes from a finished sign-in attempt, never from this function.
        {},
    )
    for overrides, code in [(each, "22023") for each in invalid] + [(each, "42501") for each in refused]:
        async with app.connect() as conn:
            with pytest.raises(DBAPIError) as caught:
                await conn.scalar(CREATE_WITH, session_arguments(tenant_a) | overrides)
            assert sqlstate(caught.value) == code, overrides
            assert "Failing row" not in str(caught.value)
    async with app.connect() as conn:
        legacy = session_arguments(TENANT_1_ID, method="password_legacy", mfa_age=None)
        assert await conn.scalar(CREATE_WITH, legacy) == legacy["id"]
        await conn.commit()
    assert await owner.scalar(text("select count(*) from staff_sessions")) == 1


@pytest.mark.parametrize("status", ["onboarding", "suspended", "offboarding"])
async def test_staff_sign_in_while_their_tenant_is_not_yet_or_no_longer_active(
    owner: AsyncConnection, app: AppRole, status: str
) -> None:
    """An onboarding tenant's chain admin accepts the DPA before it can be activated (E05-S01), suspended
    tenants keep their compliance features and offboarding ones export their data (E05-S05). The session
    carries the status, so the application limits what each may do."""
    tenant = await add_tenant(owner, await add_cluster(owner, "shared-2"), "night-clinic", status=status)
    token = token_hash()
    async with app.connect() as conn:
        await new_session(conn, tenant, uuid.uuid7(), token)
        await conn.commit()
    async with app.connect() as conn:
        session = (await conn.execute(RESOLVE, {"hash": token, "idle": IDLE, "touch": TOUCH_AFTER})).one()
    assert (session.tenant_id, session.tenant_status) == (tenant, status)


async def test_revoked_sessions_and_disabled_links_stay_that_way(
    owner: AsyncConnection, app: AppRole
) -> None:
    """Review M8 and L3: no un-revoke of a staff or operator session, no re-enabling of an identity link."""
    tenant_a, _ = await two_tenants(owner)
    user = uuid.uuid7()
    async with app.connect() as conn:
        await new_session(conn, tenant_a, user, token_hash())
        await conn.commit()
    async with app.connect(tenant_a) as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.scalar(REVOKE, {"user": user, "session": None, "reason": "bored"})
        assert sqlstate(caught.value) == "22023"
    async with app.connect(tenant_a) as conn:
        assert await conn.scalar(REVOKE, {"user": user, "session": None, "reason": "logout"}) == 1
        await conn.commit()
    await link_identity(owner, "sub-9", tenant_a, user, status="disabled")
    operator = await add_operator(owner, "meera")
    session = text(
        "insert into operator_sessions (operator_id, token_hash, created_at, expires_at, idle_expires_at, "
        "mfa_at) "
        "values (:operator, :hash, now() - interval '7 hours', now() + cast(:lifetime as interval), "
        "now() + interval '15 minutes', now()) returning id, created_at > now() - interval '1 minute' as "
        "pinned"
    )
    created = (
        await owner.execute(
            session, {"operator": operator, "hash": token_hash(), "lifetime": timedelta(hours=8)}
        )
    ).one()
    assert created.pinned is True
    with pytest.raises(IntegrityError, match="ck_operator_sessions_expires_at"):
        await owner.execute(
            session, {"operator": operator, "hash": token_hash(), "lifetime": timedelta(hours=8, minutes=1)}
        )
    await owner.execute(
        text("update operator_sessions set revoked_at = now() where id = :id"), {"id": created.id}
    )
    for statement in (
        "update staff_sessions set revoked_at = null, revoke_reason = null",
        "update staff_sessions set revoke_reason = 'admin'",
        "update staff_identity_index set status = 'active'",
        "update operator_sessions set revoked_at = null",
        "update operator_sessions set created_at = created_at - interval '1 minute'",
    ):
        with pytest.raises(DBAPIError) as caught:
            await owner.execute(text(statement))
        assert sqlstate(caught.value) == "42501", statement


async def test_a_login_state_is_bound_to_its_browser_and_returns_only_to_our_host(
    owner: AsyncConnection, app: AppRole
) -> None:
    """TH-101 and review L1-L2: the binding cookie's hash must match; redirects stay on a plain local path."""
    state = token_hash()
    await owner.execute(LOGIN_STATE, login_state(state=state))
    consume = {"client": "staff_web", "state": state, "bind": BIND}
    async with app.connect() as conn:
        assert (
            await conn.execute(CONSUME, consume | {"bind": hashlib.sha256(b"other").digest()})
        ).all() == []
        assert (await conn.execute(CONSUME, consume | {"client": "ops"})).all() == []
    async with app.connect() as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(CONSUME, consume | {"bind": b"short"})
        assert sqlstate(caught.value) == "22023"
    async with app.connect() as conn:
        assert len((await conn.execute(CONSUME, consume)).all()) == 1
        await conn.commit()
    with pytest.raises(IntegrityError, match="ck_oidc_login_states_consumed_at"):
        await owner.execute(
            text(
                "update oidc_login_states set consumed_at = expires_at + interval '1 second' where "
                "state_hash = :s"
            ),
            {"s": state},
        )
    with pytest.raises(IntegrityError, match="ck_oidc_login_states_hashes"):
        await owner.execute(LOGIN_STATE, login_state(bind=token_hash()[:31]))
    for path in (
        "/a//b", "/%2F%2Fevil.example", "/%5cevil.example", "/./today", "/a/../admin", "/..", "/%2e%2e/admin",
        "/x/%2E/y", "/a/.?next=1",
    ):  # fmt: skip
        with pytest.raises(IntegrityError, match="ck_oidc_login_states_redirect_path"):
            await owner.execute(LOGIN_STATE, login_state(path=path))
    for path in ("/", "/today", "/.well-known/change-password", "/a.b/c..d", "/search?q=a%20b"):
        await owner.execute(LOGIN_STATE, login_state(path=path))


CONNECTION = text(
    "insert into idp_connections (id, tenant_id, protocol, cognito_provider_name, display_name, issuer, "
    "client_id) "
    "values (:id, :tenant, 'oidc', :provider, 'Hospital single sign-on', 'https://login.example', 'client-1')"
)
DOMAIN = text(
    "insert into idp_connection_domains (connection_id, tenant_id, domain) values (:connection, :tenant, "
    ":domain)"
)


async def test_one_email_domain_leads_to_one_identity_provider(owner: AsyncConnection, app: AppRole) -> None:
    """Review M7: a domain belongs to one connection, in that connection's tenant, in lower case."""
    tenant_a, tenant_b = await two_tenants(owner)
    connection_a, connection_b = uuid.uuid7(), uuid.uuid7()
    await owner.execute(CONNECTION, {"id": connection_a, "tenant": tenant_a, "provider": "sunrise"})
    await owner.execute(CONNECTION, {"id": connection_b, "tenant": tenant_b, "provider": "dawn"})
    await owner.execute(DOMAIN, {"connection": connection_a, "tenant": tenant_a, "domain": "sunrise.example"})
    with pytest.raises(IntegrityError, match="uq_idp_connection_domains_domain"):
        await owner.execute(
            DOMAIN, {"connection": connection_b, "tenant": tenant_b, "domain": "sunrise.example"}
        )
    with pytest.raises(IntegrityError, match="fk_idp_connection_domains_connection"):
        await owner.execute(
            DOMAIN, {"connection": connection_a, "tenant": tenant_b, "domain": "dawn.example"}
        )
    for domain in ("Sunrise.Example", "sunrise", "-sunrise.example", "sunrise..example", "sun rise.example",
                   "sunrise.example.", "sunrise.example/x"):  # fmt: skip
        with pytest.raises(IntegrityError, match="ck_idp_connection_domains_domain"):
            await owner.execute(DOMAIN, {"connection": connection_b, "tenant": tenant_b, "domain": domain})
    async with app.connect(tenant_a) as conn:
        assert (await conn.execute(text("select domain from idp_connection_domains"))).scalars().all() == [
            "sunrise.example"
        ]
    async with app.connect(tenant_b) as conn:
        assert await conn.scalar(text("select count(*) from idp_connection_domains")) == 0
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(
                DOMAIN, {"connection": connection_b, "tenant": tenant_b, "domain": "dawn.example"}
            )
        assert sqlstate(caught.value) == "42501"
