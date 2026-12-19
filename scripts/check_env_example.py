"""Check that every variable the code reads is in a `.env.example`, with a comment and no real value.

P1-S07-AC4. Run with the backend's Python, which has pydantic-settings; CI runs it through
apps/backend/tests/unit/test_check_env_example.py. By hand, from apps/backend:
    uv run python ../../scripts/check_env_example.py

What it checks:
- Backend: every field of every pydantic-settings class under apps/backend/src, and every literal
  `os.environ` / `os.getenv` read in apps/backend/{src,scripts,migrations}, is in the root `.env.example`.
  A required field must be listed uncommented so a copied file has a line to fill in.
- Frontend: every `process.env.NAME` / `process.env["NAME"]` in each apps/* package is in that app's
  `.env.example`, except variables the platform sets (NODE_ENV, NEXT_RUNTIME, CI). Any other `process.env` use must be
  declared in DYNAMIC_READS with the names it can read.
- Every variable in an example sits in a block (lines between blank lines) with a prose comment above it,
  and is listed once. A secret (a SecretStr field, or a name with PASSWORD, PASSWD, PWD, SECRET, TOKEN,
  CREDENTIAL, PRIVATE or DSN, or ending in _KEY or _KEYS) holds no value or only placeholders, commented out
  or not.
- Whatever its name, no value holds a URL with a password (scheme://user:password@host, unless the password
  is a placeholder) or a known credential shape (AWS access key id, GitHub, Slack, live API and Razorpay
  keys, JWT, PEM private key, a Telegram-like bot token). The shapes are prefixes, not an exhaustive list.
- A line that looks like a variable but is not NAME=value with an upper-case name (`export NAME=`,
  `NAME = value`, a lower-case or hyphenated name) fails, so no variable slips past these checks unread.

Not covered: tests (their tuning knobs such as EVAL_RUNS are documented beside them), PowerShell scripts,
and names assembled at run time outside the declared dynamic reads. Prints names and paths only, never
values. Exit code 0 when clean, 1 when something is missing or wrong.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import re
import sys
import typing
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ".env.example"

# Set by Node.js, Next.js or the CI runner, never by an operator.
PLATFORM_VARIABLES = frozenset({"NODE_ENV", "NEXT_RUNTIME", "CI"})
# Files that read process.env with a computed key, and every name they can read.
E2E_ACCOUNTS = (
    "E2E_ADMIN_USERNAME",
    "E2E_ADMIN_PASSWORD",
    "E2E_RECEPTIONIST_USERNAME",
    "E2E_RECEPTIONIST_PASSWORD",
)
DYNAMIC_READS: dict[str, tuple[str, ...]] = {
    "apps/web/tests/e2e/global-setup.ts": E2E_ACCOUNTS,
    "apps/web/tests/e2e/support.ts": E2E_ACCOUNTS,
}
FRONTEND_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"})
SKIPPED_DIRS = frozenset(
    {"node_modules", ".next", "dist", "build", "out", "coverage", "playwright-report", "test-results"}
)
BACKEND_CODE_DIRS = ("src", "scripts", "migrations")

_LINE = re.compile(r"^(?P<commented>#\s*)?(?P<name>[A-Z][A-Z0-9_]*)=(?P<value>.*)$")
_NAME_LIKE = re.compile(r"(?:#\s*)?(?:export\s+)?[A-Za-z_][A-Za-z0-9_-]*\s*=")
_SECRET_NAME = re.compile(r"PASSWORD|PASSWD|PWD|SECRET|TOKEN|CREDENTIAL|PRIVATE|DSN|_KEYS?$")
# <kid>:<key> is the LLD 11.2 form for keys listed with their ids.
_PLACEHOLDER = re.compile(r"change-me|.*replace-with.*|<[^<>]+>(?::<[^<>]+>)*")
_URL_PASSWORD = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/?#@\s]*:(?P<password>[^/?#@\s]+)@")
_TOKEN_SHAPE = re.compile(
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}"
    r"|\bxox[abposr]-[\w-]{10,}"
    r"|\b(?:sk|rk)_(?:live|test)_\w{10,}|\brzp_(?:live|test)_\w{8,}|\bsk-[\w-]{20,}"
    r"|\beyJ[\w-]{8,}\.[\w-]{8,}\."
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b\d{6,12}:[\w-]{30,}"
)
_ENV_DOT = re.compile(r"process\.env\.([A-Za-z_][A-Za-z0-9_]*)")
_ENV_LITERAL = re.compile(r"""process\.env\[\s*(["'`])([A-Za-z_][A-Za-z0-9_]*)\1\s*\]""")
_ENV_ANY = re.compile(r"process\.env\b")


@dataclass
class Entry:
    name: str
    line: int
    commented: bool
    has_value: bool
    placeholder_only: bool
    credential_like: bool
    documented: bool


@dataclass
class Example:
    path: Path
    entries: dict[str, Entry] = field(default_factory=dict)
    duplicates: list[Entry] = field(default_factory=list)
    unreadable: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class Setting:
    name: str
    owner: str
    required: bool
    secret: bool


class Report:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.problems: list[str] = []

    def add(self, path: Path, name: str, message: str) -> None:
        self.problems.append(f"{self.relative(path)}: {name}: {message}")

    def relative(self, path: Path) -> str:
        try:
            return path.relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()


def is_placeholder(value: str) -> bool:
    return all(not part.strip() or _PLACEHOLDER.fullmatch(part.strip()) for part in value.split(","))


def looks_like_credential(value: str) -> bool:
    """A URL with a real password, or a known credential shape, whatever the variable is called."""
    url_password = any(
        not _PLACEHOLDER.fullmatch(match["password"]) for match in _URL_PASSWORD.finditer(value)
    )
    return url_password or _TOKEN_SHAPE.search(value) is not None


def read_example(path: Path) -> Example:
    example = Example(path)
    block_has_prose = False
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line:
            block_has_prose = False
            continue
        match = _LINE.match(line)
        if match is None:
            if _NAME_LIKE.match(line):
                example.unreadable.append(number)
            block_has_prose = block_has_prose or line.startswith("#")
            continue
        value = match["value"].strip()
        entry = Entry(
            name=match["name"],
            line=number,
            commented=match["commented"] is not None,
            has_value=bool(value),
            placeholder_only=is_placeholder(value),
            credential_like=looks_like_credential(value),
            documented=block_has_prose,
        )
        if entry.name in example.entries:
            example.duplicates.append(entry)
        else:
            example.entries[entry.name] = entry
    return example


def check_example(example: Example, secrets: set[str], report: Report) -> None:
    for entry in [*example.entries.values(), *example.duplicates]:
        if not entry.documented:
            report.add(
                example.path, entry.name, f"line {entry.line} has no comment line above it in its block"
            )
        secret = entry.name in secrets or _SECRET_NAME.search(entry.name) is not None
        if secret and entry.has_value and not entry.placeholder_only:
            report.add(
                example.path,
                entry.name,
                f"line {entry.line} holds a value that is not a placeholder "
                "(leave it empty, or use change-me, replace-with-..., <...>)",
            )
        elif entry.credential_like:
            report.add(
                example.path,
                entry.name,
                f"line {entry.line} holds what looks like a credential (a URL with a password or a known "
                "token shape); use a placeholder such as <password>",
            )
    for number in example.unreadable:
        report.add(
            example.path,
            f"line {number}",
            "looks like a variable but is not in NAME=value form (upper-case name, no export, no spaces)",
        )
    for entry in example.duplicates:
        report.add(example.path, entry.name, f"listed twice (again on line {entry.line})")


def _mentions_secret(annotation: object) -> bool:
    from pydantic import SecretBytes, SecretStr

    if annotation in (SecretStr, SecretBytes):
        return True
    return any(_mentions_secret(argument) for argument in typing.get_args(annotation))


def settings_classes(backend_src: Path) -> Iterator[type[Any]]:
    """Every pydantic-settings class defined in a module under the backend's source packages."""
    from pydantic_settings import BaseSettings

    sys.path.insert(0, str(backend_src))
    for package in sorted(p.parent for p in backend_src.glob("*/__init__.py")):
        for module_path in sorted(package.rglob("*.py")):
            if "BaseSettings" not in module_path.read_text(encoding="utf-8"):
                continue
            module_name = ".".join(module_path.relative_to(backend_src).with_suffix("").parts)
            module = importlib.import_module(module_name.removesuffix(".__init__"))
            for value in vars(module).values():
                if (
                    isinstance(value, type)
                    and issubclass(value, BaseSettings)
                    and value is not BaseSettings
                    and value.__module__ == module.__name__
                ):
                    yield value


def settings_variables(classes: list[type[Any]], report: Report, config_path: Path) -> dict[str, Setting]:
    variables: dict[str, Setting] = {}
    for cls in classes:
        prefix = str(cls.model_config.get("env_prefix", ""))
        for field_name, info in cls.model_fields.items():
            alias = info.validation_alias if info.validation_alias is not None else info.alias
            if alias is not None and not isinstance(alias, str):
                report.add(
                    config_path, f"{cls.__name__}.{field_name}", "alias form not supported by this check"
                )
                continue
            name = (alias or prefix + field_name).upper()
            setting = Setting(name, cls.__name__, info.is_required(), _mentions_secret(info.annotation))
            known = variables.get(name)
            if known is not None:
                setting = Setting(
                    name, known.owner, known.required or setting.required, known.secret or setting.secret
                )
            variables[name] = setting
    return variables


def _is_environ(node: ast.expr) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "environ" and _is_os(node.value)) or (
        isinstance(node, ast.Name) and node.id == "environ"
    )


def _is_getenv(node: ast.expr) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "getenv" and _is_os(node.value)) or (
        isinstance(node, ast.Name) and node.id == "getenv"
    )


def _is_os(node: ast.expr) -> bool:
    return isinstance(node, ast.Name) and node.id == "os"


def direct_reads(source: str) -> Iterator[tuple[int, str | None]]:
    """(line, variable) for each os.environ / os.getenv read; variable is None when the key is computed."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Subscript) and _is_environ(node.value):
            key = node.slice
        elif isinstance(node, ast.Call) and node.args and _reads_environment(node.func):
            key = node.args[0]
        else:
            continue
        literal = key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else None
        yield node.lineno, literal


def _reads_environment(function: ast.expr) -> bool:
    """os.environ.get/pop/setdefault(...) or os.getenv(...)."""
    environ_method = (
        isinstance(function, ast.Attribute)
        and function.attr in {"get", "pop", "setdefault"}
        and _is_environ(function.value)
    )
    return environ_method or _is_getenv(function)


def check_backend(root: Path, backend_src: Path, report: Report) -> int:
    example_path = root / EXAMPLE
    if not example_path.is_file():
        report.add(example_path, EXAMPLE, "missing")
        return 0
    example = read_example(example_path)
    classes = list(settings_classes(backend_src))
    variables = settings_variables(classes, report, backend_src)
    for setting in variables.values():
        entry = example.entries.get(setting.name)
        if entry is None:
            report.add(example_path, setting.name, f"read by {setting.owner} but not listed")
        elif setting.required and entry.commented:
            report.add(example_path, setting.name, f"required by {setting.owner} but commented out")
    backend = backend_src.parent
    for directory in BACKEND_CODE_DIRS:
        for path in sorted((backend / directory).rglob("*.py")):
            for line, name in direct_reads(path.read_text(encoding="utf-8")):
                if name is None:
                    report.add(
                        path, f"line {line}", "dynamic environment read; read settings through a class"
                    )
                elif name not in example.entries:
                    report.add(path, name, f"read on line {line} but not listed in {EXAMPLE}")
    check_example(example, {s.name for s in variables.values() if s.secret}, report)
    return len(classes)


def frontend_files(app: Path) -> Iterator[Path]:
    for path in sorted(app.rglob("*")):
        relative = path.relative_to(app).parts
        if path.suffix in FRONTEND_SUFFIXES and path.is_file() and not SKIPPED_DIRS.intersection(relative):
            yield path


def check_frontend(root: Path, report: Report) -> int:
    reads = 0
    for app in sorted(p.parent for p in (root / "apps").glob("*/package.json")):
        needed: dict[str, Path] = {}
        for path in frontend_files(app):
            text = path.read_text(encoding="utf-8")
            named = [m.start() for m in _ENV_DOT.finditer(text)] + [
                m.start() for m in _ENV_LITERAL.finditer(text)
            ]
            for name in [m[1] for m in _ENV_DOT.finditer(text)] + [m[2] for m in _ENV_LITERAL.finditer(text)]:
                needed.setdefault(name, path)
            computed = [m.start() for m in _ENV_ANY.finditer(text) if m.start() not in named]
            if computed:
                declared = DYNAMIC_READS.get(report.relative(path))
                if declared is None:
                    report.add(path, "process.env", "dynamic read; declare its names in DYNAMIC_READS")
                else:
                    for name in declared:
                        needed.setdefault(name, path)
        needed = {name: path for name, path in needed.items() if name not in PLATFORM_VARIABLES}
        reads += len(needed)
        example_path = app / EXAMPLE
        if not needed and not example_path.is_file():
            continue
        if not example_path.is_file():
            report.add(example_path, EXAMPLE, f"missing, but {len(needed)} variables are read")
            continue
        example = read_example(example_path)
        for name, path in sorted(needed.items()):
            if name not in example.entries:
                report.add(example_path, name, f"read in {report.relative(path)} but not listed")
        check_example(example, set(), report)
    return reads


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repository root")
    parser.add_argument("--backend-src", type=Path, help="backend source folder (default: apps/backend/src)")
    args = parser.parse_args(argv)
    root: Path = args.root.resolve()
    backend_src: Path = (args.backend_src or root / "apps" / "backend" / "src").resolve()
    report = Report(root)
    classes = check_backend(root, backend_src, report)
    reads = check_frontend(root, report)
    if report.problems:
        print(f"FAILED: {len(report.problems)} problem(s) in the .env.example files")
        for problem in report.problems:
            print(f"  {problem}")
        return 1
    print(f"OK: {classes} settings classes and {reads} frontend variables are documented in {EXAMPLE} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
