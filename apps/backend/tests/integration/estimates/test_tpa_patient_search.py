"""Revisions p013 and 0056: the TPA desk template and unchanged hospital copies find patients (round trip)."""

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.shared.tenancy import TENANT_1_ID

from ..conftest import run_alembic, seed_platform
from ..scheduling.chain import build_chain
from ..test_tenant_foundation import schema_tx


async def _role_searches(engine: AsyncEngine, schema: str) -> dict[str, bool]:
    async with schema_tx(engine, schema, TENANT_1_ID) as conn:
        rows = await conn.execute(
            text(
                "select r.code, exists (select 1 from role_permissions p where p.role_id = r.id "
                "and p.permission_code = 'patients.search') from roles r order by r.code"
            )
        )
        return {str(code): bool(found) for code, found in rows.all()}


async def _template_searches(engine: AsyncEngine, schema: str) -> bool:
    async with engine.begin() as conn:
        await conn.execute(text("select set_config('search_path', :s, true)"), {"s": schema})
        found = await conn.scalar(
            text("select 'patients.search' = any (permissions) from role_templates where code = :c"),
            {"c": "tpa_desk_executive"},
        )
    return bool(found)


async def test_the_tpa_template_and_unchanged_copies_search_and_both_revisions_round_trip(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    migrator_engine: AsyncEngine,
    platform_engine: AsyncEngine,
) -> None:
    await seed_platform(platform_engine, settings)  # other tests empty the platform tables
    await build_chain(session_factory)
    schema, platform = settings.db_test_schema, settings.db_test_platform_schema
    assert await _template_searches(migrator_engine, platform)
    async with schema_tx(migrator_engine, schema, TENANT_1_ID) as conn:
        for code, version in (("tpa_desk_executive", 1), ("tpa_custom", 2)):
            await conn.execute(
                text(
                    "insert into roles (tenant_id, id, code, name, template_code, version) "
                    "values (:t, :id, :code, 'TPA desk', 'tpa_desk_executive', :v)"
                ),
                {"t": TENANT_1_ID, "id": uuid.uuid7(), "code": code, "v": version},
            )
    try:
        run_alembic(settings, "downgrade", "0055")
        run_alembic(settings, "downgrade", "p012", history="platform")
        await migrator_engine.dispose()
        assert await _role_searches(migrator_engine, schema) == {
            "tpa_custom": False,
            "tpa_desk_executive": False,
        }
        assert not await _template_searches(migrator_engine, platform)
    finally:
        run_alembic(settings, "upgrade", "head", history="platform")
        run_alembic(settings, "upgrade", "head")
        await migrator_engine.dispose()

    # A copy the hospital changed (version 2) is its own and is left alone.
    assert await _role_searches(migrator_engine, schema) == {"tpa_custom": False, "tpa_desk_executive": True}
    assert await _template_searches(migrator_engine, platform)
