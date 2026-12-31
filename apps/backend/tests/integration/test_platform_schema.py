"""The platform schema on `platform_test`: the tenant catalog of revision p001 (P2-S01-T01) and the catalog
checks every later platform revision must pass (data LLD 2.5, 2.8, 3.2, 4.9).

Rows are written as clinic_migrator, the owner: the ops role gets its login with the ops API (P2-S01-T02),
so its rights are checked through the catalog. Runtime lookups run as clinic_test_app.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from clinic.config import SchemaSet, Settings

P001_TABLES = {
    "db_clusters", "tenants", "tenant_domains", "channel_routes", "tenant_controls", "tenant_data_keys",
    "platform_audit_log", "platform_outbox_events",
}  # fmt: skip
P002_TABLES = {
    "operators", "operator_sessions", "operator_access_grants", "idp_connections", "idp_connection_domains",
    "staff_identity_index", "staff_sessions", "oidc_login_states", "role_templates",
}  # fmt: skip
P003_TABLES = {"features", "plans", "plan_features", "tenant_entitlements"}
P004_TABLES = {"unrouted_webhooks"}
P005_TABLES = {"prompt_versions", "prompt_rollouts"}
P006_TABLES = {"staff_identities", "staff_sign_in_locks", "staff_sign_in_attempts"}
P007_TABLES = {"job_runs"}
P009_TABLES = {"specialties"}
P012_TABLES = {"retention_classes"}
P014_TABLES = {"drug_master"}
EXPECTED_PLATFORM_TABLES = (
    P001_TABLES
    | P002_TABLES
    | P003_TABLES
    | P004_TABLES
    | P005_TABLES
    | P006_TABLES
    | P007_TABLES
    | P009_TABLES
    | P012_TABLES
    | P014_TABLES
)
# Template T6 (data LLD 2.5): read before a tenant is known, so enabled but not forced.
T6_TABLES = {
    "db_clusters", "tenants", "tenant_domains", "channel_routes", "staff_identity_index", "staff_sessions",
    "oidc_login_states", *P006_TABLES,
}  # fmt: skip
# T6 tables without an ops_all policy: only the owner, through definer functions, reaches them.
OWNER_ONLY_TABLES = {"oidc_login_states"} | P006_TABLES
# Template T2 tenant_read (data LLD 2.5): the app role reads its own tenant's rows.
TENANT_READ_TABLES = {
    "operator_access_grants", "idp_connections", "idp_connection_domains", "tenant_entitlements",
}  # fmt: skip
# Template T3 runtime_read: reference data the runtime roles read (no analytics role exists yet).
RUNTIME_READ_TABLES = {
    "role_templates", "features", "plans", "plan_features", "prompt_versions", "specialties",
    *P012_TABLES, *P014_TABLES,
}  # fmt: skip
LOOKUP_FUNCTIONS = {
    "resolve_channel_route": {"app", "gateway"},
    "resolve_tenant_domain": {"app"},
    "tenant_runtime_config": {"app", "maintenance"},
    "list_active_tenants": {"app", "maintenance"},
    "resolve_staff_session": {"app"},
    "create_staff_session": {"app"},
    "revoke_staff_session": {"app"},
    "staff_tenants_for_sub": {"app"},
    "consume_oidc_login_state": {"app", "ops"},
    "record_tenant_access_approval": {"app"},
    # Internal: resolves the operator of a presented session for the functions below; no runtime role runs it.
    "operator_for_session": set(),
    "resolve_operator_session": {"ops"},
    "request_operator_access": {"ops"},
    "approve_operator_access": {"ops"},
    "reject_operator_access": {"ops"},
    "revoke_operator_access": {"ops"},
    "request_channel_route_change": {"ops"},
    "approve_channel_route_change": {"ops"},
    "request_entitlement_override": {"ops"},
    "approve_entitlement_override": {"ops"},
    "withdraw_entitlement_request": {"ops"},
    "approve_prompt_version": {"ops"},
    "begin_staff_sign_in": {"app"},
    "open_staff_sign_in": {"app"},
    "renew_staff_sign_in_code": {"app"},
    "verify_staff_sign_in_code": {"app"},
    "finish_staff_sign_in": {"app"},
    "switch_staff_session": {"app"},
    "list_staff_sessions": {"app"},
    "list_staff_tenants": {"app"},
    "link_staff_identity": {"app"},
    "set_staff_identity_password": {"app"},
    "disable_staff_identity": {"app"},
    # p008: the wrapped data keys of the tenant in context; every process that encrypts fields needs them.
    "tenant_kms_key_ref": {"app", "gateway", "maintenance"},
    "add_first_tenant_data_key": {"app", "gateway", "maintenance"},
    # Internal to the sign-in functions above.
    "lock_staff_sign_in_key": set(),
    "lock_staff_sign_in_attempt": set(),
    "count_staff_sign_in_failure": set(),
    "staff_identity_of": set(),
    # p010: the AI switch of the tenant in context (P6-S08-T03); the staff API's chain admin calls it.
    "set_tenant_ai_enabled": {"app"},
}
TENANT_1_ID = uuid.UUID("00000000-0000-7000-8000-000000000001")


def sqlstate(exc: DBAPIError) -> Any:
    return getattr(exc.orig, "sqlstate", None)


@asynccontextmanager
async def on_schema(
    engine: AsyncEngine, schema: str, *, autocommit: bool = False
) -> AsyncIterator[AsyncConnection]:
    """A connection whose search_path is `schema`, reset before it goes back to the pool."""
    async with engine.connect() as conn:
        if autocommit:
            await conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.execute(text("select set_config('search_path', :schema, false)"), {"schema": schema})
        try:
            yield conn
        finally:
            await conn.rollback()
            await conn.execute(text("reset search_path"))


@pytest.fixture
def roles(settings: Settings) -> SchemaSet:
    return SchemaSet.named(settings, "test")


@pytest.fixture
async def platform(
    settings: Settings, platform_engine: AsyncEngine, clean_platform: None
) -> AsyncIterator[AsyncConnection]:
    """An owner connection on `platform_test`; each statement commits so other roles see the rows."""
    async with on_schema(platform_engine, settings.db_test_platform_schema, autocommit=True) as conn:
        yield conn


async def add_cluster(conn: AsyncConnection, name: str = "shared-1") -> uuid.UUID:
    cluster_id = uuid.uuid7()
    await conn.execute(
        text(
            "insert into db_clusters (id, name, provider, kind, pg_major, dsn_secret_arn, status) "
            "values (:id, :name, 'supabase', 'shared', 17, 'local:env', 'active')"
        ),
        {"id": cluster_id, "name": name},
    )
    return cluster_id


async def add_tenant(
    conn: AsyncConnection, cluster_id: uuid.UUID, slug: str, *, status: str | None = None
) -> uuid.UUID:
    tenant_id = uuid.uuid7()
    await conn.execute(
        text(
            "insert into tenants (id, slug, legal_name, display_name, db_cluster_id, kms_key_arn) "
            "values (:id, :slug, 'Sunrise Hospitals Pvt Ltd', 'Sunrise Hospitals', :cluster, "
            "'local:key-file')"
        ),
        {"id": tenant_id, "slug": slug, "cluster": cluster_id},
    )
    await conn.execute(text("insert into tenant_controls (tenant_id) values (:id)"), {"id": tenant_id})
    if status is not None:
        await conn.execute(
            text("update tenants set status = :status, suspended_reason = :reason where id = :id"),
            {
                "id": tenant_id,
                "status": status,
                "reason": "unpaid invoice" if status == "suspended" else None,
            },
        )
    return tenant_id


async def test_every_platform_table_has_row_level_security_and_only_t6_is_unforced(
    settings: Settings, platform_engine: AsyncEngine
) -> None:
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select c.relname, c.relrowsecurity, c.relforcerowsecurity, pg_get_userbyid(c.relowner) "
                "from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                "where n.nspname = :schema and c.relkind = 'r' and c.relname <> 'alembic_version'"
            ),
            {"schema": settings.db_test_platform_schema},
        )
        found = {name: (enabled, forced, owner) for name, enabled, forced, owner in rows}
    assert set(found) == EXPECTED_PLATFORM_TABLES
    for name, (enabled, forced, owner) in found.items():
        assert enabled, name
        assert forced is (name not in T6_TABLES), name
        assert owner == "clinic_migrator", name


async def test_policies_follow_the_templates(
    settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select tablename, policyname, cmd, roles::text[], qual, with_check from pg_policies "
                "where schemaname = :schema"
            ),
            {"schema": settings.db_test_platform_schema},
        )
        policies = {(table, name): (cmd, set(to), qual, check) for table, name, cmd, to, qual, check in rows}
    ops = roles.platform_ops_role
    helper = f"{settings.db_test_platform_schema}.current_tenant_id()"
    tenant = f"(tenant_id = ( SELECT {helper} AS current_tenant_id))"
    expected: dict[tuple[str, str], tuple[str, set[str], str | None, str | None]] = {}
    for table in EXPECTED_PLATFORM_TABLES - OWNER_ONLY_TABLES:
        to = {ops} if table in T6_TABLES else {ops, "clinic_migrator"}
        expected[(table, "ops_all")] = ("ALL", to, "true", "true")
    for table in TENANT_READ_TABLES:
        expected[(table, "tenant_read")] = ("SELECT", {roles.app_role}, tenant, None)
    # An override request has no effect, so the tenant does not see it until a second operator approves it.
    approved = "((source <> 'override'::text) OR (approved_by_operator_id IS NOT NULL))"
    expected[("tenant_entitlements", "tenant_read")] = (
        "SELECT",
        {roles.app_role},
        f"({tenant} AND {approved})",
        None,
    )
    for table in RUNTIME_READ_TABLES:
        readers = {roles.app_role, roles.gateway_role, roles.maintenance_role}
        expected[(table, "runtime_read")] = ("SELECT", readers, "true", None)
    # A rollout for one tenant is that tenant's: only the assistant reads rollouts, its own and the shared.
    expected[("prompt_rollouts", "runtime_read")] = (
        "SELECT",
        {roles.app_role},
        f"({tenant} OR (tenant_id IS NULL))",
        None,
    )
    # p008: each process that encrypts fields reads its tenant's wrapped data keys, and no other tenant's.
    keys_readers = {roles.app_role, roles.gateway_role, roles.maintenance_role}
    expected[("tenant_data_keys", "tenant_read")] = ("SELECT", keys_readers, tenant, None)
    # The scheduler starts a tenant's runs as the app role; the worker ends them as the role of the job.
    runs = {roles.app_role, roles.maintenance_role}
    expected[("job_runs", "tenant_runs")] = ("ALL", runs, tenant, tenant)
    expected[("unrouted_webhooks", "gateway_insert")] = ("INSERT", {roles.gateway_role}, None, "true")
    expected[("platform_outbox_events", "maintenance_insert")] = (
        "INSERT",
        {roles.maintenance_role},
        None,
        "true",
    )
    assert policies == expected


async def test_runtime_roles_reach_the_catalog_only_through_the_lookup_functions(
    settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    schema = settings.db_test_platform_schema
    dml = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select r, t, p from unnest(cast(:roles as text[])) r, unnest(cast(:tables as text[])) t, "
                "unnest(cast(:privileges as text[])) p "
                "where has_table_privilege(r, format('%I.%I', cast(:schema as text), t), p)"
            ),
            {
                "roles": [
                    roles.app_role,
                    roles.gateway_role,
                    roles.maintenance_role,
                    roles.platform_ops_role,
                ],
                "tables": sorted(P001_TABLES),
                "privileges": list(dml),
                "schema": schema,
            },
        )
        granted = {(role, table, privilege) for role, table, privilege in rows}
    ops = roles.platform_ops_role
    # channel_routes: p004 takes back INSERT and UPDATE; operators change routes through its functions.
    expected = {
        (ops, table, privilege)
        for table in P001_TABLES - {"platform_audit_log", "platform_outbox_events"}
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE")
        if (table, privilege) not in {("channel_routes", "INSERT"), ("channel_routes", "UPDATE")}
    } | {
        (ops, "platform_audit_log", "SELECT"),
        (ops, "platform_audit_log", "INSERT"),
        (ops, "platform_outbox_events", "SELECT"),
        (ops, "platform_outbox_events", "INSERT"),
        (roles.maintenance_role, "platform_outbox_events", "INSERT"),
    }
    assert granted == expected


async def test_the_app_role_cannot_read_the_catalog_directly(
    settings: Settings, test_engine: AsyncEngine, platform_migrated: None
) -> None:
    async with on_schema(test_engine, settings.db_test_platform_schema) as conn:
        with pytest.raises(DBAPIError) as caught:
            await conn.execute(text("select count(*) from tenants"))
    assert sqlstate(caught.value) == "42501"


async def test_definer_functions_search_pg_catalog_then_pg_temp_and_have_no_public_execute(
    settings: Settings, platform_engine: AsyncEngine, roles: SchemaSet
) -> None:
    """VULN-0003: every SECURITY DEFINER function of the schema, found in pg_proc so a new one is covered,
    lists pg_temp last; an empty search_path still searches the temporary schema first for relations and
    types (PostgreSQL 17 manual, 19.11.1 and CREATE FUNCTION, "Writing SECURITY DEFINER Functions Safely")."""
    role_names = {
        "app": roles.app_role,
        "gateway": roles.gateway_role,
        "maintenance": roles.maintenance_role,
        "ops": roles.platform_ops_role,
    }
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select p.proname, p.prosecdef, p.proconfig, pg_get_userbyid(p.proowner), "
                "has_function_privilege('public', p.oid, 'EXECUTE'), "
                "array(select r from unnest(cast(:roles as text[])) r "
                "where has_function_privilege(r, p.oid, 'EXECUTE')) "
                "from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                "where n.nspname = :schema and p.prosecdef"
            ),
            {"schema": settings.db_test_platform_schema, "roles": list(role_names.values())},
        )
        found = {
            name: (config, owner, public, set(granted)) for name, _, config, owner, public, granted in rows
        }
    assert set(found) == set(LOOKUP_FUNCTIONS)
    for name, (config, owner, public, granted) in found.items():
        assert config == ["search_path=pg_catalog, pg_temp"], name
        assert owner == "clinic_migrator", name
        assert public is False, name
        assert granted == {role_names[kind] for kind in LOOKUP_FUNCTIONS[name]}, name


async def test_functions_that_run_inside_a_definer_function_also_search_pg_temp_last(
    settings: Settings, platform_engine: AsyncEngine
) -> None:
    """VULN-0003: a guard or audit trigger fired by a definer function runs as the owner in the caller's
    session, so it needs the same path. reject_append_only_change (p001) names no relation or type."""
    async with platform_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select p.proname, p.proconfig from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                "where n.nspname = :schema and not p.prosecdef"
            ),
            {"schema": settings.db_test_platform_schema},
        )
        found = {row.proname: row.proconfig for row in rows}
    assert found.pop("reject_append_only_change") == ['search_path=""']
    assert found == {
        name: ["search_path=pg_catalog, pg_temp"]
        for name in (
            "audit_row_change", "current_tenant_id", "guard_channel_route", "guard_identity_link",
            "guard_operator_access_grant", "guard_operator_session", "guard_prompt_rollout",
            "guard_prompt_version", "guard_staff_session", "guard_tenant_entitlement",
        )
    }  # fmt: skip


async def test_a_new_tenant_starts_onboarding_and_status_takes_only_the_five_values(
    platform: AsyncConnection,
) -> None:
    cluster = await add_cluster(platform)
    tenant = await add_tenant(platform, cluster, "sunrise-hospitals")
    assert await platform.scalar(text("select status from tenants where id = :id"), {"id": tenant}) == (
        "onboarding"
    )
    for status in ("active", "suspended", "offboarding", "closed", "onboarding"):
        await platform.execute(
            text("update tenants set status = :s, suspended_reason = 'unpaid invoice' where id = :id"),
            {"s": status, "id": tenant},
        )
    with pytest.raises(IntegrityError, match="ck_tenants_status"):
        await platform.execute(text("update tenants set status = 'deleted' where id = :id"), {"id": tenant})


async def test_a_slug_is_unique_in_any_letter_case(platform: AsyncConnection) -> None:
    cluster = await add_cluster(platform)
    await add_tenant(platform, cluster, "sunrise-hospitals")
    with pytest.raises(IntegrityError, match="uq_tenants_slug"):
        await add_tenant(platform, cluster, "sunrise-hospitals")
    with pytest.raises(IntegrityError, match="ck_tenants_slug"):
        await add_tenant(platform, cluster, "Sunrise-Hospitals")
    assert await platform.scalar(text("select count(*) from tenants")) == 1


async def test_a_suspended_tenant_needs_a_reason(platform: AsyncConnection) -> None:
    cluster = await add_cluster(platform)
    tenant = await add_tenant(platform, cluster, "sunrise-hospitals", status="active")
    with pytest.raises(IntegrityError, match="ck_tenants_suspended"):
        await platform.execute(
            text("update tenants set status = 'suspended', suspended_reason = null where id = :id"),
            {"id": tenant},
        )


async def test_tenants_and_clusters_stay_in_mumbai(platform: AsyncConnection) -> None:
    cluster = await add_cluster(platform)
    tenant = await add_tenant(platform, cluster, "sunrise-hospitals")
    with pytest.raises(IntegrityError, match="ck_tenants_data_region"):
        await platform.execute(
            text("update tenants set data_region = 'eu-west-3' where id = :id"), {"id": tenant}
        )
    with pytest.raises(IntegrityError, match="ck_db_clusters_region"):
        await platform.execute(
            text("update db_clusters set region = 'eu-west-3' where id = :id"), {"id": cluster}
        )
    with pytest.raises(IntegrityError, match="ck_db_clusters_cmk"):
        await platform.execute(
            text("update db_clusters set cmk_key_arn = 'arn:aws:kms:ap-south-1:0:key/x' where id = :id"),
            {"id": cluster},
        )


async def test_resolve_channel_route_returns_only_the_active_route(
    settings: Settings, platform: AsyncConnection, test_engine: AsyncEngine
) -> None:
    cluster = await add_cluster(platform)
    tenant = await add_tenant(platform, cluster, "sunrise-hospitals", status="active")
    await platform.execute(
        text(
            "insert into channel_routes (id, tenant_id, channel, external_key, status) values "
            "(:a, :t, 'whatsapp', 'pnid-100', 'active'), (:b, :t, 'whatsapp', 'pnid-200', 'disabled')"
        ),
        {"a": uuid.uuid7(), "b": uuid.uuid7(), "t": tenant},
    )
    with pytest.raises(IntegrityError, match="ux_channel_routes_active"):
        await platform.execute(
            text(
                "insert into channel_routes (id, tenant_id, channel, external_key) "
                "values (:id, :t, 'whatsapp', 'pnid-100')"
            ),
            {"id": uuid.uuid7(), "t": tenant},
        )
    lookup = text("select * from resolve_channel_route(:channel, :key)")
    async with on_schema(test_engine, settings.db_test_platform_schema) as conn:
        found = (await conn.execute(lookup, {"channel": "whatsapp", "key": "pnid-100"})).all()
        disabled = (await conn.execute(lookup, {"channel": "whatsapp", "key": "pnid-200"})).all()
        unknown = (await conn.execute(lookup, {"channel": "telegram", "key": "pnid-100"})).all()
    assert [tuple(row) for row in found] == [(tenant, None, cluster, "active")]
    assert (disabled, unknown) == ([], [])


async def test_resolve_tenant_domain_matches_active_hosts_in_any_case(
    settings: Settings, platform: AsyncConnection, test_engine: AsyncEngine
) -> None:
    cluster = await add_cluster(platform)
    tenant = await add_tenant(platform, cluster, "sunrise-hospitals", status="active")
    await platform.execute(
        text(
            "insert into tenant_domains (id, tenant_id, host, kind, status) values "
            "(:a, :t, 'sunrise.care.example.com', 'patient_web', 'active'), "
            "(:b, :t, 'book.sunrise.example', 'patient_web', 'pending_dns')"
        ),
        {"a": uuid.uuid7(), "b": uuid.uuid7(), "t": tenant},
    )
    with pytest.raises(IntegrityError, match="ck_tenant_domains_host"):
        await platform.execute(
            text(
                "insert into tenant_domains (id, tenant_id, host, kind) "
                "values (:id, :t, 'Other.Example.com', 'staff_web')"
            ),
            {"id": uuid.uuid7(), "t": tenant},
        )
    lookup = text("select * from resolve_tenant_domain(:host)")
    async with on_schema(test_engine, settings.db_test_platform_schema) as conn:
        found = (await conn.execute(lookup, {"host": "Sunrise.Care.Example.com"})).all()
        pending = (await conn.execute(lookup, {"host": "book.sunrise.example"})).all()
    assert [tuple(row) for row in found] == [(tenant, "patient_web", cluster, "active")]
    assert pending == []


async def test_runtime_config_and_active_tenant_list(
    settings: Settings, platform: AsyncConnection, test_engine: AsyncEngine
) -> None:
    cluster = await add_cluster(platform)
    active = await add_tenant(platform, cluster, "sunrise-hospitals", status="active")
    suspended = await add_tenant(platform, cluster, "dawn-clinic", status="suspended")
    await add_tenant(platform, cluster, "new-hospital")
    await platform.execute(
        text(
            "update tenant_controls set ai_enabled = false, ai_disabled_reason = 'drill' "
            "where tenant_id = :id"
        ),
        {"id": suspended},
    )
    async with on_schema(test_engine, settings.db_test_platform_schema) as conn:
        config = (
            await conn.execute(text("select * from tenant_runtime_config(:id)"), {"id": suspended})
        ).one()
        missing = (
            await conn.execute(text("select * from tenant_runtime_config(:id)"), {"id": uuid.uuid7()})
        ).all()
        listed = (await conn.execute(text("select * from list_active_tenants()"))).all()
    assert (config.tenant_id, config.status, config.ai_enabled, config.read_only_mode) == (
        suspended,
        "suspended",
        False,
        False,
    )
    assert (config.db_cluster_id, config.timezone, config.tier) == (cluster, "Asia/Kolkata", "pooled")
    assert missing == []
    # p007: a suspended tenant keeps compliance jobs and reminders (D-72); one that is onboarding has none.
    assert [tuple(row) for row in listed] == [
        (active, cluster, "Asia/Kolkata", False, "active"),
        (suspended, cluster, "Asia/Kolkata", False, "suspended"),
    ]


async def test_the_platform_audit_log_is_append_only_even_for_the_owner(platform: AsyncConnection) -> None:
    await platform.execute(
        text(
            "insert into platform_audit_log (actor_type, actor_id, action, target_type, result) "
            "values ('system', 'test', 'tenant.created', 'tenant', 'ok')"
        )
    )
    for statement in ("update platform_audit_log set result = 'error'", "delete from platform_audit_log"):
        with pytest.raises(DBAPIError, match="append-only") as caught:
            await platform.execute(text(statement))
        assert sqlstate(caught.value) == "42501"
    with pytest.raises(IntegrityError, match="ck_platform_audit_log_actor_type"):
        await platform.execute(
            text(
                "insert into platform_audit_log (actor_type, action, target_type, result) "
                "values ('patient', 'x', 'tenant', 'ok')"
            )
        )


async def test_outbox_payloads_are_bounded(platform: AsyncConnection) -> None:
    insert = text(
        "insert into platform_outbox_events (event_type, aggregate_type, aggregate_id, payload) "
        "values ('tenant.created', 'tenant', :id, cast(:payload as jsonb))"
    )
    await platform.execute(insert, {"id": uuid.uuid7(), "payload": '{"schema_version": 1}'})
    with pytest.raises(IntegrityError, match="ck_platform_outbox_events_payload"):
        await platform.execute(insert, {"id": uuid.uuid7(), "payload": '{"x": "' + "a" * 70000 + '"}'})
