"""The platform schema lint against the migrated `platform_test` schema (P2-S01-AC5, CTL-42)."""

import subprocess
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from clinic.config import Settings
from lint_platform_schema import ALLOWLIST_PATH, fetch_columns, lint, load_allowlist

from .conftest import BACKEND_DIR


async def test_the_migrated_platform_schema_passes(settings: Settings, platform_engine: AsyncEngine) -> None:
    async with platform_engine.connect() as conn:
        columns = await fetch_columns(conn, settings.db_test_platform_schema)
    assert lint(columns, load_allowlist(ALLOWLIST_PATH)) == []
    assert "tenants" in columns


async def test_a_planted_phone_column_fails(settings: Settings, platform_engine: AsyncEngine) -> None:
    schema = settings.db_test_platform_schema
    async with platform_engine.connect() as conn:
        # Planted and inspected in one transaction that is rolled back, so nothing is left behind.
        await conn.execute(text("select set_config('search_path', :schema, true)"), {"schema": schema})
        await conn.execute(text("alter table tenants add column phone text"))
        columns = await fetch_columns(conn, schema)
        await conn.rollback()
    assert lint(columns, load_allowlist(ALLOWLIST_PATH)) == [
        "tenants.phone: not in the column allow-list",
        "tenants.phone: looks like patient data (phone number) and has no reviewed reason",
    ]


def test_the_command_passes_on_the_test_schema(platform_migrated: None) -> None:
    result = subprocess.run(
        [sys.executable, "scripts/lint_platform_schema.py", "--schema-set", "test"],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "0 findings" in result.stdout
