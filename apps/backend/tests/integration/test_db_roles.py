"""Role attributes and settings from infrastructure/db/bootstrap.sql and bootstrap_phase2.sql (P1-S08-AC1,
P1-S08-AC4, P2-S04-AC2).

Supabase stores its platform logs, including Postgres statement logs, in the EU (data LLD 5.8), so no
role of ours may log SQL text, and pgaudit must not be enabled.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import Settings

PHASE1_ROLES = ("clinic_migrator", "clinic_app", "clinic_test_app")
APP_ROLES = ("clinic_app", "clinic_test_app")
# infrastructure/db/bootstrap_phase2.sql (data LLD 2.3): role -> statement_timeout
PHASE2_ROLES = {
    "clinic_gateway": "2s", "clinic_agent_state": "5s", "clinic_analytics_ro": "30s",
    "clinic_platform_ops": "10s", "clinic_maintenance": "60s",
    "clinic_test_gateway": "2s", "clinic_test_agent_state": "5s", "clinic_test_analytics_ro": "30s",
    "clinic_test_platform_ops": "10s", "clinic_test_maintenance": "60s",
}  # fmt: skip
RUNTIME_ROLES = (*APP_ROLES, *PHASE2_ROLES)


async def _role_settings(engine: AsyncEngine, roles: tuple[str, ...]) -> dict[str, dict[str, object]]:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolinherit, rolconfig "
                "from pg_roles where rolname = any(:roles)"
            ),
            {"roles": list(roles)},
        )
        return {
            row.rolname: {
                "superuser": row.rolsuper,
                "bypassrls": row.rolbypassrls,
                "createrole": row.rolcreaterole,
                "createdb": row.rolcreatedb,
                "inherit": row.rolinherit,
                "config": dict(item.split("=", 1) for item in row.rolconfig or ()),
            }
            for row in rows
        }


async def test_phase1_and_phase2_roles_are_least_privilege(migrator_engine: AsyncEngine) -> None:
    expected = PHASE1_ROLES + tuple(PHASE2_ROLES)
    roles = await _role_settings(migrator_engine, expected)
    assert set(roles) == set(expected)
    for name, role in roles.items():
        flags = (role["superuser"], role["bypassrls"], role["createrole"], role["createdb"], role["inherit"])
        assert flags == (False, False, False, False, False), name


async def test_app_roles_have_the_runtime_limits(migrator_engine: AsyncEngine) -> None:
    roles = await _role_settings(migrator_engine, APP_ROLES)
    for name in APP_ROLES:
        config = roles[name]["config"]
        assert isinstance(config, dict)
        assert config.get("statement_timeout") == "10s", name
        assert config.get("idle_in_transaction_session_timeout") == "30s", name


async def test_phase2_roles_have_their_runtime_limits(migrator_engine: AsyncEngine) -> None:
    roles = await _role_settings(migrator_engine, tuple(PHASE2_ROLES))
    for name, timeout in PHASE2_ROLES.items():
        config = roles[name]["config"]
        assert isinstance(config, dict)
        assert config.get("statement_timeout") == timeout, name
        if name.endswith("gateway"):
            assert config.get("idle_in_transaction_session_timeout") == "5s", name
        read_only = "on" if name.endswith("analytics_ro") else None
        assert config.get("default_transaction_read_only") == read_only, name


async def test_no_runtime_role_owns_anything_or_acts_as_another_role(migrator_engine: AsyncEngine) -> None:
    """P2-S04-AC2. Policies bind an owner only under FORCE, and an owner can drop them; a membership would add
    another role's rights to a runtime role. pg_shdepend lists what a role owns in every database."""
    async with migrator_engine.connect() as conn:
        owned = {
            row.rolname: row.objects
            for row in await conn.execute(
                text(
                    "select r.rolname, count(*) as objects from pg_shdepend d "
                    "join pg_roles r on r.oid = d.refobjid where d.refclassid = 'pg_authid'::regclass "
                    "and d.deptype = 'o' and r.rolname = any(:roles) group by r.rolname"
                ),
                {"roles": ["clinic_migrator", *RUNTIME_ROLES]},
            )
        }
        memberships = (
            await conn.execute(
                text(
                    "select m.rolname as member, g.rolname as role from pg_auth_members a "
                    "join pg_roles m on m.oid = a.member join pg_roles g on g.oid = a.roleid "
                    "where m.rolname = any(:roles)"
                ),
                {"roles": ["clinic_migrator", *RUNTIME_ROLES]},
            )
        ).all()
    assert set(owned) == {"clinic_migrator"}  # it owns every table, so the query does find owners
    assert memberships == []


async def test_no_role_of_ours_logs_statements(migrator_engine: AsyncEngine) -> None:
    roles = await _role_settings(migrator_engine, PHASE1_ROLES + tuple(PHASE2_ROLES))
    for name, role in roles.items():
        config = role["config"]
        assert isinstance(config, dict)
        assert config.get("log_statement") == "none", name


async def test_statement_logging_is_off_in_new_sessions(
    migrator_engine: AsyncEngine, test_engine: AsyncEngine
) -> None:
    """The role setting must also win over the server-wide value (log_statement = 'ddl' on Supabase)."""
    for engine in (migrator_engine, test_engine):
        async with engine.connect() as conn:
            assert await conn.scalar(text("select current_setting('log_statement')")) == "none"


async def test_pgaudit_is_not_enabled(migrator_engine: AsyncEngine) -> None:
    async with migrator_engine.connect() as conn:
        installed = await conn.scalar(text("select count(*) from pg_extension where extname = 'pgaudit'"))
        # Session auditing works from shared_preload_libraries alone, so the setting matters too; on a
        # server without the library the setting does not exist and current_setting(..., true) is NULL.
        session_log = await conn.scalar(text("select current_setting('pgaudit.log', true)"))
        role_settings = await conn.scalar(
            text(
                "select count(*) from pg_db_role_setting s, unnest(s.setconfig) as item "
                "where item like 'pgaudit.%'"
            )
        )
    assert installed == 0
    assert session_log in (None, "none")
    assert role_settings == 0


async def test_each_schema_is_reachable_only_by_its_own_roles(
    settings: Settings, migrator_engine: AsyncEngine
) -> None:
    expected = {
        settings.db_schema: {
            "clinic_migrator", "clinic_app", "clinic_gateway", "clinic_agent_state", "clinic_maintenance",
        },
        settings.db_test_schema: {
            "clinic_migrator", "clinic_test_app", "clinic_test_gateway", "clinic_test_agent_state",
            "clinic_test_maintenance",
        },
        settings.db_platform_schema: {
            "clinic_migrator", "clinic_app", "clinic_gateway", "clinic_platform_ops", "clinic_maintenance",
        },
        settings.db_test_platform_schema: {
            "clinic_migrator", "clinic_test_app", "clinic_test_gateway", "clinic_test_platform_ops",
            "clinic_test_maintenance",
        },
    }  # fmt: skip
    # anon and authenticated exist only on Supabase; they must never reach these schemas.
    candidates = sorted(set(PHASE1_ROLES) | set(PHASE2_ROLES) | {"anon", "authenticated"})
    async with migrator_engine.connect() as conn:
        for schema, allowed in expected.items():
            rows = await conn.execute(
                text(
                    "select rolname, has_schema_privilege(rolname, :schema, 'USAGE') from pg_roles "
                    "where rolname = any(:roles)"
                ),
                {"schema": schema, "roles": candidates},
            )
            granted = {role for role, usage in rows if usage}
            assert granted == allowed, schema
            public = await conn.scalar(
                text(
                    "select count(*) from pg_namespace n, aclexplode(n.nspacl) a "
                    "where n.nspname = :schema and a.grantee = 0"
                ),
                {"schema": schema},
            )
            assert public == 0, schema
