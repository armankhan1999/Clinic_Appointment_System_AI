"""`python -m clinic.entrypoints.migrate [--schema-set dev|test]`: the pre-deploy migration job (LLD 6.8).

Runs Alembic as the migrator role (ADR-224): the platform history first, then the tenant history, each to
head, as docs/operations/runbook.md does by hand. Gating which revisions may run before a deploy is
P1-S06-T03; the checkpointer schema setup (LLD 9.7) comes with the assistant. Then the data jobs that
revisions leave to the application, because they need its keys: `backfill_account_holders` after 0013
(E06-S01-T03; data LLD 4.4). Exits 0 when both histories are at head and the jobs finished, 1 when a
migration or a job fails (logged by exception type and location only: database errors can
quote SQL and values) or is refused because an earlier run is unfinished (logged with the way out).
"""

import argparse
import asyncio
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import structlog
from alembic import command
from alembic.config import Config

from clinic.config import DbTarget, SchemaSet, Settings, get_settings
from clinic.db.session import make_engine, make_session_factory
from clinic.db.unfinished import UnfinishedMigrationError
from clinic.entrypoints.startup import load_settings
from clinic.observability import safe_exception_fields
from clinic.patients.jobs import BackfillCounts, backfill_account_holders
from clinic.shared.crypto import build_crypto
from clinic.shared.db.due_tenants import scheduled_tenants

log = structlog.get_logger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[3]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
# The tenant catalog (platform) exists before tenant revisions that may read it (runbook.md "Migrations").
HISTORIES = ("platform", "tenant")
TARGET = "head"

type Upgrade = Callable[[str, str, str], None]
type Backfill = Callable[[Settings, str], BackfillCounts]


def alembic_config(history: str, schema_set: str) -> Config:
    """The alembic.ini section of one history, with `-x schema_set=...` as migrations/env.py reads it."""
    config = Config(str(ALEMBIC_INI), ini_section=history)
    config.cmd_opts = argparse.Namespace(x=[f"schema_set={schema_set}"])
    config.attributes["command"] = "upgrade"  # env.py cannot tell it from a call in code (rule M-2)
    return config


def alembic_upgrade(history: str, schema_set: str, target: str) -> None:
    # alembic.ini's prepend_sys_path entries (src, migrations/tenant) are relative to the working directory.
    os.chdir(BACKEND_DIR)
    command.upgrade(alembic_config(history, schema_set), target)


async def _backfill(settings: Settings, schema_set: str) -> BackfillCounts:
    """Runs as the runtime role of the schema set, under each tenant's context and row-level security, with
    the keys of the running app."""
    names = SchemaSet.named(settings, schema_set)
    engine = make_engine(DbTarget.app(settings) if schema_set == "dev" else DbTarget.test(settings), settings)
    try:
        tenants = [t.tenant_id for t in await scheduled_tenants(engine, names.platform_schema)]
        sessions = make_session_factory(engine)
        return await backfill_account_holders(
            sessions, build_crypto(settings, sessions, names.platform_schema), tenants
        )
    finally:
        await engine.dispose()


def run_backfills(settings: Settings, schema_set: str) -> BackfillCounts:
    return asyncio.run(_backfill(settings, schema_set))


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m clinic.entrypoints.migrate")
    parser.add_argument(
        "--schema-set",
        choices=("dev", "test"),
        default="dev",
        help="the running app's schemas (dev) or their _test twins (test); data LLD 4.9",
    )
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    upgrade: Upgrade = alembic_upgrade,
    backfill: Backfill = run_backfills,
) -> int:
    args = parse_args(argv)
    # migrations/env.py reads the same settings; validating them first gives a clean error without values.
    settings = load_settings("migrate", get_settings)
    log.info("process_started", process="migrate", schema_set=args.schema_set, target=TARGET)
    for history in HISTORIES:
        try:
            upgrade(history, args.schema_set, TARGET)
        except UnfinishedMigrationError as exc:  # its message holds revision names only
            log.error(
                "migration_failed",
                history=history,
                schema_set=args.schema_set,
                unfinished=str(exc.mark) if exc.mark else None,
                reason=str(exc),
            )
            return 1
        except Exception as exc:  # any failure stops the job; logged without its message
            log.error(
                "migration_failed", history=history, schema_set=args.schema_set, **safe_exception_fields(exc)
            )
            return 1
        log.info("migration_applied", history=history, schema_set=args.schema_set, target=TARGET)
    try:
        counts = backfill(settings, args.schema_set)
    except Exception as exc:  # logged without its message, as above
        log.error("backfill_failed", schema_set=args.schema_set, **safe_exception_fields(exc))
        return 1
    if counts.failed_tenants:
        log.error("backfill_failed", schema_set=args.schema_set, failed_tenants=len(counts.failed_tenants))
        return 1
    log.info("process_finished", process="migrate")
    return 0


if __name__ == "__main__":
    sys.exit(main())
