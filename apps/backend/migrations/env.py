"""Alembic environment for both migration histories, run as clinic_migrator (D-17, D-20, data LLD 4.9).

alembic.ini names the history of each section: `tenant` (Phase 1's 0001-0003 and every later clinic
revision; every cluster) or `platform` (the tenant catalog; the shared cluster only). The schema comes from
-x schema_set=dev|test (data LLD 4.9) or, as in Phase 1, -x schema=<name>; the default is the dev set.
Each history keeps its version table inside its own schema.
"""

import asyncio
import json
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, text

from clinic.config import DbTarget, SchemaSet, Settings, get_settings
from clinic.db.registry import metadata
from clinic.db.session import make_engine
from clinic.db.unfinished import alembic_command, read_mark, require_continuation

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

history = config.get_main_option("history")
if history not in ("tenant", "platform"):
    raise SystemExit(
        f"alembic.ini section [{config.config_ini_section}] must set history = tenant or platform"
    )


def _schema_set(settings: Settings, arguments: dict[str, str]) -> SchemaSet:
    if "schema_set" in arguments and "schema" in arguments:
        raise SystemExit("pass -x schema_set=... or -x schema=..., not both")
    if "schema_set" in arguments:
        return SchemaSet.named(settings, arguments["schema_set"])
    if "schema" not in arguments:
        return SchemaSet.named(settings, "dev")
    schema = arguments["schema"]
    schema_set = SchemaSet.containing(settings, schema)  # rejects any schema that is not configured
    if schema != (schema_set.tenant_schema if history == "tenant" else schema_set.platform_schema):
        raise SystemExit(f"schema {schema!r} does not belong to the {history} history")
    return schema_set


settings = get_settings()
schema_set = _schema_set(settings, context.get_x_argument(as_dictionary=True))
schema = schema_set.tenant_schema if history == "tenant" else schema_set.platform_schema
target = DbTarget.migrator(settings, schema)
config.attributes["schema"] = schema
config.attributes["app_role"] = schema_set.app_role
config.attributes["schema_set"] = schema_set
STATEMENT_TIMEOUT = "15min"


def _run(connection: Connection) -> None:
    # Session-level setting, committed before Alembic opens its own transaction.
    connection.execute(text(f'SET search_path TO "{schema}"'))
    # Data LLD 2.3: a migration session gives up on any statement after 15 minutes, whatever it waits on;
    # each revision's lock_timeout bounds a single lock wait. A concurrent build stopped by it is left
    # INVALID, and the re-run drops and rebuilds it (rule M-4).
    connection.execute(text(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'"))
    connection.commit()
    applied = connection.execute(text("SHOW statement_timeout")).scalar_one()
    # Data LLD 4.1 rule M-2: a step-by-step revision that stopped part way left a mark on the version table.
    unfinished = read_mark(connection, schema)
    connection.commit()
    session = {
        "report": "migration_session",
        "history": history,
        "schema": schema,
        "statement_timeout": applied,
        "unfinished": str(unfinished) if unfinished else None,
    }
    print(json.dumps(session), flush=True)
    context.configure(
        connection=connection,
        # The ORM models describe the tenant schema only; the platform history has no models yet.
        target_metadata=metadata if history == "tenant" else None,
        version_table_schema=schema,
        # Data LLD 4.1 rule M-2: a failure rolls back one revision, and a re-run starts from it.
        transaction_per_migration=True,
    )
    if unfinished:
        version = context.get_context().get_current_revision()
        connection.commit()
        require_continuation(unfinished, alembic_command(config), version)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    # No client-side limit: the server's statement_timeout (in _run) and lock_timeout (rules M-3, M-4)
    # bound every wait, and a concurrent index build waits for each open writer of its table.
    engine = make_engine(target, settings, null_pool=True, command_timeout=None)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline SQL generation is not supported; run against the database.")
asyncio.run(_run_async())
