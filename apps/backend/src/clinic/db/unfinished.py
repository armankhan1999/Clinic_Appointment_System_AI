"""The mark a step-by-step migration leaves until it is finished (data LLD 4.1 rule M-2, 4.3).

A revision that runs in an autocommit block commits each statement on its own, and Alembic changes the version
row only after the last one. Stopped part way, the schema is neither the old one nor the new one while the
version still names the old one, so the next run in the other direction, or an upgrade past it, would succeed
over missing keys. Such a revision therefore records its run before its first statement, as a comment on its
history's own alembic_version table: no new table, no grant, and it outlives a killed process. It clears the
mark in the transaction that also changes the version row, so the two cannot disagree. migrations/env.py reads
the mark before any revision runs and lets only the same run go on.
"""

import re
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Literal, Protocol

from alembic.config import Config
from sqlalchemy import Connection, text

type Direction = Literal["upgrade", "downgrade"]

PREFIX = "unfinished migration: "
# Commands that run env.py without changing the schema. `stamp` writes the version only; the mark stays.
UNRESTRICTED = frozenset({"current", "history", "stamp"})
LOCK_TIMEOUT = "3s"
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_REVISION = re.compile(r"[a-z0-9_]{1,32}")
_MARK = re.compile(rf"{PREFIX}(upgrade|downgrade) ({_REVISION.pattern}) to ({_REVISION.pattern})")


class UnfinishedMigrationError(RuntimeError):
    """The schema is between two revisions, and this run is not the one that finishes it."""

    def __init__(self, message: str, mark: Unfinished | None = None) -> None:
        super().__init__(message)
        self.mark = mark


@dataclass(frozen=True)
class Unfinished:
    """A run that has started and not finished: the version still says `start`."""

    direction: Direction
    start: str
    end: str

    def __str__(self) -> str:
        return f"{self.direction} {self.start} to {self.end}"

    @property
    def comment(self) -> str:
        return f"{PREFIX}{self}"

    def way_out(self, version: str | None) -> str:
        """The commands that finish this run from `version`, and for an upgrade those that undo it."""
        finish = _commands(version, self.start, self.direction, self.end)
        if self.direction == "downgrade":
            return f"Finish it with {finish}, then run this command again."
        undo = _commands(version, self.end, "downgrade", self.start)
        return f"Finish it with {finish}, or undo it with {undo}; then run this command again."


def _commands(version: str | None, start: str, direction: Direction, end: str) -> str:
    stamp = "" if version == start else f"`stamp {start}`, then "
    return f"{stamp}`{direction} {end}`"


def parse_mark(comment: str | None) -> Unfinished | None:
    if comment is None or not comment.startswith(PREFIX):
        return None
    match = _MARK.fullmatch(comment)
    if match is None:
        raise UnfinishedMigrationError(
            "the comment on alembic_version says a migration is unfinished, but it cannot be read. Nothing "
            "was changed. Find out which run stopped (docs/operations/runbooks/tenancy-migration.md)."
        )
    direction: Direction = "upgrade" if match[1] == "upgrade" else "downgrade"
    return Unfinished(direction, match[2], match[3])


def read_mark(connection: Connection, schema: str) -> Unfinished | None:
    """None too when the version table does not exist yet, as before a history's first upgrade."""
    comment = connection.execute(
        text("SELECT obj_description(to_regclass(:version_table), 'pg_class')"),
        {"version_table": f'"{schema}".alembic_version'},
    ).scalar_one()
    return parse_mark(comment)


def alembic_command(config: Config) -> str | None:
    """The Alembic command this run belongs to; None when it cannot be told.

    Alembic has no documented call for it before the run: on_version_apply reports each step after it ran,
    and an upgrade that is already at its target has no step. A caller in code says it in Config.attributes;
    on the command line it is the `cmd` entry of Config.cmd_opts, whose content Alembic does not document
    (tests/unit/test_unfinished_migration.py fails if an update moves it). None is refused, never waved on.
    """
    declared = config.attributes.get("command")
    if isinstance(declared, str):
        return declared
    command = getattr(config.cmd_opts, "cmd", None)
    function: Callable[..., object] | None = command[0] if isinstance(command, tuple) and command else None
    return getattr(function, "__name__", None)


def require_continuation(mark: Unfinished, command: str | None, version: str | None) -> None:
    """Refuse any run that would change the schema, except the one that finishes or undoes the marked run."""
    if command in UNRESTRICTED or (command == mark.direction and version == mark.start):
        return
    # Undo: the operator has stamped the half-built revision, whose downgrade removes what it finds. The
    # reverse is refused on purpose: a half-removed revision is finished, never built on.
    if mark.direction == "upgrade" and command == "downgrade" and version == mark.end:
        return
    raise UnfinishedMigrationError(
        f"refused: the {mark} stopped part way, so the schema is between the two revisions. Nothing was "
        f"changed. {mark.way_out(version)}",
        mark,
    )


class StepContext(Protocol):
    """What step_by_step uses of Alembic's MigrationContext."""

    def autocommit_block(self) -> AbstractContextManager[None]: ...

    def execute(self, sql: str) -> None: ...


@contextmanager
def step_by_step(
    context: StepContext, schema: str, direction: Direction, start: str, end: str
) -> Iterator[None]:
    """Alembic's autocommit block for a revision's steps, under a mark that only a completed run clears.

    Make every check that can refuse the run before this block: a refused run must leave no mark.
    """
    if not _IDENTIFIER.fullmatch(schema):
        raise ValueError(f"unsafe identifier {schema!r}")
    if not (_REVISION.fullmatch(start) and _REVISION.fullmatch(end)):
        raise ValueError(f"unsafe revision in {start!r} to {end!r}")
    comment = Unfinished(direction, start, end).comment
    context.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    context.execute(f"COMMENT ON TABLE \"{schema}\".alembic_version IS '{comment}'")
    # Alembic commits the transaction before the block as it enters it (documented), and the mark with it.
    with context.autocommit_block():
        yield
    # The revision is back in a transaction of its own, in which Alembic then writes the version row.
    context.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    context.execute(f'COMMENT ON TABLE "{schema}".alembic_version IS NULL')
