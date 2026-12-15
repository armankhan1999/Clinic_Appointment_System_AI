"""P1-S08-T05 (P1-S08-AC4, data LLD 4.1 rule M-14): SQL text is never built by string formatting.

Values reach the database only as bound parameters. This test fails on SQL text built with an f-string, `%`,
`.format()` (including a SQL template with `{name}` fields formatted elsewhere) or `+` in the application
(`src`), its scripts and the migrations, unless every formatted expression is an identifier that the code
checks against a fixed pattern or constant set and that is named, with the check, in CHECKED_IDENTIFIERS.

ruff's S608 (enabled through the `S` rule set) catches DML built this way but not DDL, GRANT or SET
(probed with ruff 0.17.3 on 15 Dec 2026), which is where migrations format identifiers; this guard covers
both. Not detected, as with S608: SQL text that reaches a query through a variable assembled elsewhere
(`sql = base; sql += name`), `str.join` of fragments, and fragments without a statement keyword.
"""

import ast
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from string import Formatter

import pytest

BACKEND = Path(__file__).resolve().parents[2]
SCANNED_ROOTS = (BACKEND / "src", BACKEND / "scripts", BACKEND / "migrations")

_CHECKED_SCHEMA_SET = "_target() checks every SchemaSet name against _IDENTIFIER before any statement"
# Expressions that may be formatted into SQL text, per file (relative to apps/backend), with the check that
# makes each one a safe identifier. A new expression, or an old one in a new file, needs a new entry.
CHECKED_IDENTIFIERS: dict[str, dict[str, str]] = {
    "migrations/env.py": {
        "schema": "SchemaSet.named/.containing return only the configured schema names; quoted",
    },
    "migrations/platform/versions/p001_tenant_catalog.py": {
        "table": "loop over the constant tuples T6_TABLES, FORCED_TABLES, OPS_DML_TABLES and TABLES",
        "roles.platform_ops_role": _CHECKED_SCHEMA_SET,
        "roles.maintenance_role": _CHECKED_SCHEMA_SET,
        "schema": _CHECKED_SCHEMA_SET,
        "signature": "keys of the constant FUNCTIONS mapping",
        "grantees": "joined role names from _function_grants(roles), each checked in _target()",
        "settings_table": "built from schema_set.tenant_schema, checked in _target(), and quoted",
        "{s}": "FUNCTIONS templates, formatted with s=schema, which _target() checks",
    },
    "migrations/tenant/fingerprint.py": {
        "row": "column names from the constant TABLES specs, each checked and quoted by _quoted()",
        "key": "key column from the constant TABLES specs, checked and quoted by _quoted()",
        "source": "schema and table names checked and quoted by _quoted()",
        "numbered": "subquery text built in the same function from the checked row, key and source",
        "ranges": "subquery text built in the same function from the checked numbered query",
        "calls": "set_config/current_setting calls whose names and values are bind parameters",
        "i": "integer loop index that numbers bind-parameter names (:n0, :v0, ...)",
    },
    "migrations/tenant/versions/0001_baseline.py": {
        "schema": _CHECKED_SCHEMA_SET.replace("every SchemaSet name", "the schema and app role"),
        "app_role": _CHECKED_SCHEMA_SET.replace("every SchemaSet name", "the schema and app role"),
        "table": "loop over the constant tuple TABLES",
    },
    "migrations/tenant/versions/0003_login_failures.py": {
        "_app_role()": "_app_role() returns the role only after the _IDENTIFIER check",
    },
}

# DML anywhere in the text; DDL, DCL and session commands only where a statement starts, so prose such as
# "section [x] must set history = tenant" is not SQL.
_STATEMENT_START = r"(?:\A|;)\s*"
_SQL = re.compile(
    r"\bselect\b.+?\bfrom\b"
    r"|\binsert\s+into\b"
    r"|\bupdate\s+[\w\"?.]+\s+set\b"
    r"|\bdelete\s+from\b"
    r"|\bmerge\s+into\b"
    r"|\bselect\s+[\w\"?.]+\s*\("
    r"|\bset_config\s*\("
    rf"|{_STATEMENT_START}select\s+\?"
    rf"|{_STATEMENT_START}(?:create|alter|drop)\s+(?:or\s+replace\s+)?(?:unique\s+)?(?:temp(?:orary)?\s+)?"
    r"(?:table|index|schema|role|user|policy|function|procedure|view|materialized\s+view|trigger|sequence"
    r"|extension|type|domain|database|default\s+privileges|publication|subscription|rule|aggregate)\b"
    rf"|{_STATEMENT_START}(?:grant|revoke|truncate|vacuum|analyze|reindex|explain|refresh\s+materialized"
    r"|comment\s+on|lock\s+table|copy\s+[\w\"?.]+\s+(?:from|to))\b"
    rf"|{_STATEMENT_START}(?:call\s+[\w\"?.]+\s*\(|do\s+\$)"
    rf"|{_STATEMENT_START}(?:set|reset)\s+(?:local\s+|session\s+)?[\w\"?.]+\s*(?:=|\bto\b|\Z|;)"
    rf"|{_STATEMENT_START}with\s+(?:recursive\s+)?[\w\"?]+\s+as\s*\(",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class Finding:
    line: int
    form: str
    expressions: tuple[str, ...]


def looks_like_sql(text: str) -> bool:
    return _SQL.search(text) is not None


def _literal_text(node: ast.expr) -> str | None:
    """The text of a string literal; f-string fields become '?'. None for anything that is not a literal."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "?"
            for part in node.values
        )
    return None


def _fields(node: ast.JoinedStr) -> list[str]:
    return [ast.unparse(part.value) for part in node.values if isinstance(part, ast.FormattedValue)]


def _formatted_in(part: ast.expr) -> list[str]:
    """The expressions one operand of a `+` chain adds to the text: none for a plain literal."""
    if isinstance(part, ast.JoinedStr):
        return _fields(part)
    return [] if _literal_text(part) is not None else [ast.unparse(part)]


def _concatenated(node: ast.expr) -> list[ast.expr]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _concatenated(node.left) + _concatenated(node.right)
    return [node]


def _template_fields(text: str) -> list[str]:
    """`str.format` replacement fields such as {s} or {0}; `{}` is skipped because SQL writes '{}'::jsonb."""
    try:
        parsed = list(Formatter().parse(text))
    except ValueError:
        return []
    return [f"{{{name}}}" for _, name, _, _ in parsed if name and (name.isidentifier() or name.isdigit())]


def _docstrings(tree: ast.Module) -> set[int]:
    nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                nodes.add(id(first.value))
    return nodes


def sql_built_by_formatting(source: str) -> list[Finding]:
    """Every place in `source` where SQL text is built by formatting, with the expressions formatted in."""
    tree = ast.parse(source)
    docstrings = _docstrings(tree)
    nested_additions = {
        id(child)
        for node in ast.walk(tree)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add)
        for child in (node.left, node.right)
    }
    in_fstrings = {
        id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values
    }
    findings: set[Finding] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr) and _fields(node):
            text = _literal_text(node)
            if text is not None and looks_like_sql(text):
                findings.add(Finding(node.lineno, "f-string", tuple(_fields(node))))
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            text = _literal_text(node.left)
            if text is not None and looks_like_sql(text):
                operands = node.right.elts if isinstance(node.right, ast.Tuple) else [node.right]
                findings.add(Finding(node.lineno, "%", tuple(ast.unparse(item) for item in operands)))
        elif (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format"
        ):
            text = _literal_text(node.func.value)
            if text is not None and looks_like_sql(text):
                arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
                findings.add(
                    Finding(node.lineno, ".format()", tuple(ast.unparse(item) for item in arguments))
                )
        elif (
            isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and id(node) not in nested_additions
        ):
            parts = _concatenated(node)
            joined = " ".join(_literal_text(part) or "?" for part in parts)
            formatted = [expression for part in parts for expression in _formatted_in(part)]
            if formatted and looks_like_sql(joined):
                findings.add(Finding(node.lineno, "+", tuple(formatted)))
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and id(node) not in in_fstrings
            and (fields := _template_fields(node.value))
            and looks_like_sql(node.value)
        ):
            findings.add(Finding(node.lineno, "format template", tuple(dict.fromkeys(fields))))
    return sorted(findings, key=lambda finding: (finding.line, finding.form))


def violations(path: Path, relative: str) -> list[str]:
    allowed = CHECKED_IDENTIFIERS.get(relative, {})
    return [
        f"{relative}:{finding.line} SQL built with {finding.form} from {list(unchecked)}"
        for finding in sql_built_by_formatting(path.read_text(encoding="utf-8"))
        if (unchecked := [expression for expression in finding.expressions if expression not in allowed])
    ]


def scan(roots: tuple[Path, ...], base: Path) -> dict[str, list[str]]:
    files = sorted(path for root in roots for path in root.rglob("*.py"))
    found: dict[str, list[str]] = {}
    for path in files:
        relative = path.relative_to(base).as_posix()
        if problems := violations(path, relative):
            found[relative] = problems
    return found


UNSAFE = {
    "f-string query": "phone = input()\nQUERY = f\"SELECT * FROM appointments WHERE phone = '{phone}'\"\n",
    "percent format": (
        "def q(name: str) -> str:\n    return \"SELECT id FROM doctors WHERE name = '%s'\" % name\n"
    ),
    "str.format": "def q(table: str) -> str:\n    return 'DELETE FROM {} WHERE id = 1'.format(table)\n",
    "concatenation": "def q(table: str) -> str:\n    return 'SELECT id FROM ' + table + ' WHERE id = :id'\n",
    "update set": "def q(table: str) -> str:\n    return f'UPDATE {table} SET status = :status'\n",
    "ddl": "def q(table: str) -> str:\n    return f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY'\n",
    "grant": "def q(role: str) -> str:\n    return f'GRANT SELECT ON patients TO {role}'\n",
    "session set": "def q(schema: str) -> str:\n    return f'SET search_path TO {schema}'\n",
    "set_config": (
        "def q(tenant: str) -> str:\n    return f\"select set_config('app.tenant_id', '{tenant}', true)\"\n"
    ),
    "bare select list": "def q(expression: str) -> str:\n    return f'SELECT {expression}'\n",
    "format template": "SQL = 'CREATE FUNCTION {s}.lookup() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$'\n",
    "multi-line f-string": (
        "def q(column: str) -> str:\n"
        "    return (\n        'SELECT count(*) '\n        f'FROM t WHERE {column} = 1'\n    )\n"
    ),
}

SAFE = {
    "bound parameters": (
        "from sqlalchemy import text\nQ = text('SELECT id FROM doctors WHERE name = :name')\n"
    ),
    "literal pieces only": "Q = 'SELECT id ' + 'FROM doctors'\nR = ('SELECT id ' 'FROM doctors')\n",
    "prose with set": (
        "def m(section: str) -> str:\n    return f'section [{section}] must set history = tenant'\n"
    ),
    "prose with fields": "def m(day: str) -> str:\n    return f'Please choose a doctor for {day}.'\n",
    "json default": "DDL = \"ALTER TABLE t ADD COLUMN meta jsonb NOT NULL DEFAULT '{}'::jsonb\"\n",
    "transaction-local set_config": (
        "from sqlalchemy import text\nQ = text(\"select set_config('app.tenant_id', :t, true)\")\n"
    ),
    "docstring": '"""Never write f"SELECT * FROM {table}" or "ALTER TABLE {t}" in code."""\n',
    "log message": "def m(n: int) -> str:\n    return f'deleted {n} rows'\n",
}


@pytest.mark.parametrize("source", UNSAFE.values(), ids=UNSAFE.keys())
def test_the_guard_finds_sql_built_by_formatting(source: str) -> None:
    assert sql_built_by_formatting(source)


@pytest.mark.parametrize("source", SAFE.values(), ids=SAFE.keys())
def test_the_guard_allows_bound_parameters_literals_and_prose(source: str) -> None:
    assert sql_built_by_formatting(source) == []


def test_a_module_with_an_fstring_query_fails_the_check(tmp_path: Path) -> None:
    module = tmp_path / "src" / "clinic" / "fixture_query.py"
    module.parent.mkdir(parents=True)
    module.write_text(UNSAFE["f-string query"], encoding="utf-8")
    assert scan((tmp_path / "src",), tmp_path) == {
        "src/clinic/fixture_query.py": [
            "src/clinic/fixture_query.py:2 SQL built with f-string from ['phone']"
        ]
    }


def test_an_identifier_allowed_in_one_file_is_not_allowed_in_another(tmp_path: Path) -> None:
    module = tmp_path / "src" / "clinic" / "fixture_ddl.py"
    module.parent.mkdir(parents=True)
    module.write_text(UNSAFE["ddl"], encoding="utf-8")
    assert "migrations/tenant/versions/0001_baseline.py" in CHECKED_IDENTIFIERS
    assert "table" in CHECKED_IDENTIFIERS["migrations/tenant/versions/0001_baseline.py"]
    assert list(scan((tmp_path / "src",), tmp_path)) == ["src/clinic/fixture_ddl.py"]


def test_ruff_s608_also_rejects_the_fixture_query(tmp_path: Path) -> None:
    module = tmp_path / "fixture_query.py"
    module.write_text(UNSAFE["f-string query"], encoding="utf-8")
    result = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [sys.executable, "-m", "ruff", "check", "--isolated", "--no-cache", "--select", "S608",
         "--output-format", "concise", str(module)],
        capture_output=True,
        text=True,
        check=False,
    )  # fmt: skip
    assert result.returncode == 1
    assert "S608" in result.stdout


def test_ruff_keeps_s608_on_for_application_scripts_and_migrations() -> None:
    config = tomllib.loads((BACKEND / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["lint"]
    assert "S" in config["select"]
    assert not {"S", "S6", "S60", "S608"} & set(config.get("ignore", []))
    for pattern, codes in config.get("per-file-ignores", {}).items():
        if not pattern.startswith("tests/"):
            assert not {"S", "S6", "S60", "S608"} & set(codes), pattern


def test_sql_is_never_built_by_formatting_except_from_checked_identifiers() -> None:
    assert all(root.is_dir() for root in SCANNED_ROOTS)
    assert scan(SCANNED_ROOTS, BACKEND) == {}


def test_every_checked_identifier_entry_is_still_used() -> None:
    used = {
        (relative, expression)
        for relative in CHECKED_IDENTIFIERS
        for finding in sql_built_by_formatting((BACKEND / relative).read_text(encoding="utf-8"))
        for expression in finding.expressions
    }
    stale = [
        f"{relative}: {expression}"
        for relative, expressions in CHECKED_IDENTIFIERS.items()
        for expression in expressions
        if (relative, expression) not in used
    ]
    assert stale == []
