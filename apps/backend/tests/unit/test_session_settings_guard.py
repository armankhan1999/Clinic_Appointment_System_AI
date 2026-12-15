"""P2-S02-T03 (data LLD 2.6, backend LLD 6.4): tenant context lives only in the transaction.

Application code runs on pooled connections, where a session-level setting outlives its transaction and
reaches the next borrower, possibly another tenant's request. This test fails on any session-level `SET`
statement or `set_config(..., false)` (or a third argument that is not a literal `true`) in a SQL string of
the application or its scripts. The one documented exception is the LangGraph checkpointer wrapper, which
must use `set_config(..., false)` on its autocommit connection and reset it on return; it may not use a
plain `SET`. Migrations are out of scope: they run on a direct NullPool connection (migrations/env.py).
"""

import ast
import re
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
SCANNED_ROOTS = (BACKEND / "src" / "clinic", BACKEND / "scripts")
# Backend LLD 9 (assistant package layout): assistant/infra/checkpointer.py. Not built yet.
CHECKPOINTER_WRAPPER = Path("src/clinic/assistant/infra/checkpointer.py")

_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
# One SQL value: a quoted string or identifier, a bind parameter, an f-string field ('?') or a bare word.
_VALUE = r"(?:'(?:[^']|'')*'|\"[^\"]*\"|:\w+|\$\d+|\?|[\w.+-]+)"
# A whole statement that sets a run-time parameter for the session. The transaction-scoped forms (SET LOCAL,
# SET TRANSACTION, SET CONSTRAINTS) are allowed. Requiring the statement to end after its value(s) keeps
# prose such as "set DB_SSL_ROOT_CERT to enable certificate verification" out.
_SESSION_SET = re.compile(
    r"^set\s+(?!local\b|transaction\b|constraints\b)(?:session\s+)?"
    r"(?:(?:role|session\s+authorization|time\s+zone|session\s+characteristics)\b"
    rf"|[a-z_][\w.\"]*\s*(?:=|\bto\b)\s*{_VALUE}(?:\s*,\s*{_VALUE})*\s*$)",
    re.IGNORECASE,
)
_SET_CONFIG = re.compile(r"\bset_config\s*\(", re.IGNORECASE)


def _split_arguments(sql: str, start: int) -> list[str] | None:
    """Top-level arguments of the call whose '(' is just before `start`; None if unbalanced."""
    depth = 0
    current: list[str] = []
    arguments: list[str] = []
    for char in sql[start:]:
        if char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                arguments.append("".join(current).strip())
                return arguments
            depth -= 1
        elif char == "," and depth == 0:
            arguments.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    return None


def session_level_settings(sql: str) -> list[str]:
    """The reasons this SQL text would change a setting beyond its transaction (empty when it would not)."""
    text = _LINE_COMMENT.sub(" ", _BLOCK_COMMENT.sub(" ", sql))
    findings = [
        f"session-level SET: {statement.strip()[:60]!r}"
        for statement in text.split(";")
        if _SESSION_SET.match(statement.strip())
    ]
    for match in _SET_CONFIG.finditer(text):
        arguments = _split_arguments(text, match.end())
        if arguments is None or len(arguments) != 3 or arguments[2].lower() != "true":
            call = text[match.start() :][:60]
            findings.append(f"set_config without a literal true third argument: {call!r}")
    return findings


def _docstring_nodes(tree: ast.Module) -> set[int]:
    nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                nodes.add(id(first.value))
    return nodes


def string_literals(source: str) -> list[str]:
    """Every string literal except docstrings; f-strings are joined with '?' for each replacement field."""
    tree = ast.parse(source)
    docstrings = _docstring_nodes(tree)
    inside_fstrings = {
        id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values
    }
    literals: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            literals.append(
                "".join(
                    part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "?"
                    for part in node.values
                )
            )
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and id(node) not in inside_fstrings
        ):
            literals.append(node.value)
    return literals


def violations_in(source: str, *, checkpointer_wrapper: bool = False) -> list[str]:
    findings = [finding for literal in string_literals(source) for finding in session_level_settings(literal)]
    if checkpointer_wrapper:
        findings = [f for f in findings if not f.startswith("set_config")]
    return findings


@pytest.mark.parametrize(
    "sql",
    [
        "SET app.tenant_id = 'x'",
        "set app.tenant_id to '0193f6c2'",
        "SET SESSION app.tenant_id = :t",
        "SET search_path TO clinic",
        'SET search_path TO "clinic", public',
        "SET ROLE clinic_app",
        "SET SESSION AUTHORIZATION clinic_migrator",
        "SET TIME ZONE 'UTC'",
        "begin; SET statement_timeout = 0; commit",
        "select set_config('app.tenant_id', :tenant_id, false)",
        "select set_config('app.tenant_id', :tenant_id, :is_local)",
        "select set_config('app.tenant_id', coalesce(:t, ''), FALSE)",
        "select set_config('app.tenant_id', :t)",
    ],
)
def test_the_guard_catches_session_level_settings(sql: str) -> None:
    assert session_level_settings(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SET LOCAL app.tenant_id = 'x'",
        "SET TRANSACTION READ ONLY",
        "SET CONSTRAINTS ALL DEFERRED",
        "select set_config('app.tenant_id', :tenant_id, true), set_config('app.actor', :actor, TRUE)",
        "select set_config('app.tenant_id', coalesce(:t, ''), true)",
        "UPDATE appointments\nSET status = 'cancelled' WHERE id = :id",
        "insert into t (a) values (1) on conflict (a) do update set a = excluded.a",
        "SET LOCAL ROLE clinic_app",
        "Set your reminder for tomorrow",
        "set DB_SSL_ROOT_CERT to enable certificate verification",
        "-- SET app.tenant_id = 'x'\nselect 1",
    ],
)
def test_the_guard_allows_transaction_local_forms_and_ordinary_sql(sql: str) -> None:
    assert session_level_settings(sql) == []


def test_the_guard_reads_fstrings_and_skips_docstrings() -> None:
    source = (
        '"""SET app.tenant_id = \'x\' is what this module must never do."""\n'
        "schema = 'clinic'\n"
        "SQL = f'SET search_path TO {schema}'\n"
    )
    assert len(violations_in(source)) == 1


def test_only_the_checkpointer_wrapper_may_use_the_session_form_of_set_config() -> None:
    source = (
        "SQL = \"select set_config('app.tenant_id', $1, false)\"\nRESET = 'SET app.tenant_id = DEFAULT'\n"
    )
    assert len(violations_in(source)) == 2
    assert violations_in(source, checkpointer_wrapper=True) == [
        "session-level SET: 'SET app.tenant_id = DEFAULT'"
    ]


def test_application_code_never_changes_a_setting_beyond_its_transaction() -> None:
    files = sorted(path for root in SCANNED_ROOTS for path in root.rglob("*.py"))
    assert files, "nothing scanned"
    found = {
        str(path.relative_to(BACKEND)): problems
        for path in files
        if (
            problems := violations_in(
                path.read_text(encoding="utf-8"),
                checkpointer_wrapper=path.relative_to(BACKEND) == CHECKPOINTER_WRAPPER,
            )
        )
    }
    assert found == {}
