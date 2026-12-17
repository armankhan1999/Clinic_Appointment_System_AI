"""`python -m clinic.entrypoints.migrate [--schema-set dev|test]`: the pre-deploy migration job (LLD 6.8).

Runs Alembic as the migrator role (ADR-224): the platform history first, then the tenant history, each to
head, as docs/operations/runbook.md does by hand. Gating which revisions may run before a deploy is
P1-S06-T03; the checkpointer schema setup (LLD 9.7) comes with the assistant. Exits 0 when both histories
are at head, 1 when a migration fails (logged by exception type and location only: database errors can
quote SQL and values) or is refused because an earlier run is unfinished (logged with the way out).
"""

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import structlog
from alembic import command
from alembic.config import Config

from clinic.config import get_settings
from clinic.db.unfinished import UnfinishedMigrationError
from clinic.entrypoints.startup import load_settings
from clinic.observability import safe_exception_fields

log = structlog.get_logger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[3]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
# The tenant catalog (platform) exists before tenant revisions that may read it (runbook.md "Migrations").
HISTORIES = ("platform", "tenant")
TARGET = "head"

type Upgrade = Callable[[str, str, str], None]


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


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m clinic.entrypoints.migrate")
    parser.add_argument(
        "--schema-set",
        choices=("dev", "test"),
        default="dev",
        help="the running app's schemas (dev) or their _test twins (test); data LLD 4.9",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, *, upgrade: Upgrade = alembic_upgrade) -> int:
    args = parse_args(argv)
    # migrations/env.py reads the same settings; validating them first gives a clean error without values.
    load_settings("migrate", get_settings)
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
    log.info("process_finished", process="migrate")
    return 0


if __name__ == "__main__":
    sys.exit(main())
