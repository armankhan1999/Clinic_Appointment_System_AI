"""Rule M-2 for step-by-step revisions (P2-S04-T03, P2-S05-T03; data LLD 4.1, 4.3): a run that stopped part
way leaves a mark, and until that run is finished no other run may change the schema. The database side is in
tests/integration/test_unfinished_migrations.py."""

import ast
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from alembic.config import CommandLine, Config

from clinic.db.unfinished import (
    Unfinished,
    UnfinishedMigrationError,
    alembic_command,
    parse_mark,
    require_continuation,
    step_by_step,
)
from clinic.entrypoints import migrate

from .messaging_doubles import log_events
from .test_config import make_settings

BACKEND = Path(__file__).resolve().parents[2]
DOWN = Unfinished("downgrade", "0005", "0004")
UP = Unfinished("upgrade", "0004", "0005")


@pytest.mark.parametrize("mark", [DOWN, UP, Unfinished("downgrade", "p006", "base")])
def test_a_mark_is_read_back_from_its_comment(mark: Unfinished) -> None:
    assert parse_mark(mark.comment) == mark


@pytest.mark.parametrize("comment", [None, "", "The tenant history's version."])
def test_any_other_comment_is_not_a_mark(comment: str | None) -> None:
    assert parse_mark(comment) is None


def test_a_damaged_mark_stops_every_run() -> None:
    with pytest.raises(UnfinishedMigrationError, match="cannot be read"):
        parse_mark("unfinished migration: downgrade 0005")


@pytest.mark.parametrize(
    ("mark", "command", "version"),
    [
        (DOWN, "downgrade", "0005"),
        (UP, "upgrade", "0004"),
        # The way to undo an upgrade that cannot be finished: stamp it, then its downgrade reads the catalog.
        (UP, "downgrade", "0005"),
        *[(mark, command, "0005") for mark in (DOWN, UP) for command in ("current", "history", "stamp")],
    ],
)
def test_the_same_run_may_go_on_and_reading_or_stamping_the_version_still_works(
    mark: Unfinished, command: str, version: str
) -> None:
    require_continuation(mark, command, version)


@pytest.mark.parametrize(
    ("mark", "command", "version", "way_out"),
    [
        # `upgrade head` from the half-removed revision, and `upgrade head` when it already is the head.
        (DOWN, "upgrade", "0005", "Finish it with `downgrade 0004`"),
        # A stamp does not repair the schema, so it does not lift the mark.
        (DOWN, "upgrade", "0004", "Finish it with `stamp 0005`, then `downgrade 0004`"),
        (DOWN, "upgrade", "0006", "Finish it with `stamp 0005`, then `downgrade 0004`"),
        (DOWN, "downgrade", "0004", "Finish it with `stamp 0005`, then `downgrade 0004`"),
        (DOWN, "upgrade", None, "Finish it with `stamp 0005`, then `downgrade 0004`"),
        # A half-built revision cannot be stepped over in the other direction either.
        (UP, "downgrade", "0004", "Finish it with `upgrade 0005`, or undo it with `stamp 0005`, then"),
        (UP, "upgrade", "0005", "Finish it with `stamp 0004`, then `upgrade 0005`, or undo it with `down"),
        # A command this module does not know is refused, not waved through.
        (DOWN, "revision", "0005", "Finish it with `downgrade 0004`"),
        (DOWN, None, "0005", "Finish it with `downgrade 0004`"),
        (UP, None, "0004", "Finish it with `upgrade 0005`"),
    ],
)
def test_every_other_run_is_refused_and_told_the_way_out(
    mark: Unfinished, command: str | None, version: str | None, way_out: str
) -> None:
    with pytest.raises(UnfinishedMigrationError) as refused:
        require_continuation(mark, command, version)
    assert way_out in str(refused.value)
    assert str(mark) in str(refused.value)
    assert "Nothing was changed" in str(refused.value)


@pytest.mark.parametrize(
    "argv",
    [["upgrade", "head"], ["downgrade", "-1"], ["stamp", "0005"], ["current"], ["history"], ["check"]],
)
def test_the_command_is_read_from_alembics_own_command_line(argv: list[str]) -> None:
    """Alembic documents Config.cmd_opts, not its `cmd` entry: this fails if an Alembic update moves it."""
    options = CommandLine().parser.parse_args(argv)
    assert alembic_command(Config(cmd_opts=options)) == argv[0]


def test_a_command_run_from_code_is_unknown_unless_it_says_what_it_is() -> None:
    assert alembic_command(Config()) is None
    assert alembic_command(migrate.alembic_config("tenant", "test")) == "upgrade"


def test_the_migration_job_fails_and_logs_the_way_out(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(migrate, "get_settings", make_settings)

    def refused(history: str, schema_set: str, target: str) -> None:
        require_continuation(DOWN, "upgrade", "0005")

    assert migrate.main([], upgrade=refused) == 1
    [failed] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "migration_failed"]
    assert (failed["history"], failed["unfinished"]) == ("platform", "downgrade 0005 to 0004")
    assert "Finish it with `downgrade 0004`" in failed["reason"]


class RecordingContext:
    """The two MigrationContext calls step_by_step makes, in order."""

    def __init__(self) -> None:
        self.events: list[str] = []

    @contextmanager
    def autocommit_block(self) -> Iterator[None]:
        self.events.append("autocommit begins")
        try:
            yield
        finally:
            self.events.append("autocommit ends")

    def execute(self, sql: str) -> None:
        self.events.append(sql)


MARKED = "COMMENT ON TABLE \"clinic_x\".alembic_version IS 'unfinished migration: downgrade 0005 to 0004'"
CLEARED = 'COMMENT ON TABLE "clinic_x".alembic_version IS NULL'


BRIEFLY = "SET LOCAL lock_timeout = '3s'"


def test_the_mark_is_committed_before_the_first_step_and_cleared_with_the_version_row() -> None:
    """Set before the block, because entering it commits the revision's transaction; cleared after it, in the
    transaction in which Alembic also writes the version: a process that dies in between leaves the mark."""
    context = RecordingContext()
    with step_by_step(context, "clinic_x", "downgrade", "0005", "0004"):
        context.execute("first step")
    assert context.events == [
        BRIEFLY, MARKED, "autocommit begins", "first step", "autocommit ends", BRIEFLY, CLEARED,
    ]  # fmt: skip


def test_a_step_that_fails_leaves_the_mark() -> None:
    context = RecordingContext()
    with (
        pytest.raises(RuntimeError, match="lock timeout"),
        step_by_step(context, "clinic_x", "downgrade", "0005", "0004"),
    ):
        raise RuntimeError("lock timeout")
    assert MARKED in context.events
    assert CLEARED not in context.events


@pytest.mark.parametrize("names", [('x"; --', "0005", "0004"), ("clinic_x", "0005'", "0004")])
def test_only_checked_names_reach_the_statement(names: tuple[str, str, str]) -> None:
    context = RecordingContext()
    schema, revision, down_revision = names
    with (
        pytest.raises(ValueError, match="unsafe"),
        step_by_step(context, schema, "downgrade", revision, down_revision),
    ):
        pass
    assert context.events == []


# p004's upgrade validates its constraints after one transaction that does the rest. It is applied on dev and
# a rerun goes straight to the validation, so it has no half-built state a later run could step over.
UNMARKED = {("p004_channel_route_approval.py", "upgrade")}


def test_every_step_by_step_revision_marks_its_runs() -> None:
    """Both histories: a revision that commits statement by statement goes through step_by_step()."""
    unmarked = set()
    for path in sorted((BACKEND / "migrations").glob("*/versions/*.py")):
        for function in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(function, ast.FunctionDef) and function.name in ("upgrade", "downgrade"):
                calls = {
                    node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                    for node in ast.walk(function)
                    if isinstance(node, ast.Call)
                }
                if "autocommit_block" in calls:
                    unmarked.add((path.name, function.name))
    assert unmarked == UNMARKED
