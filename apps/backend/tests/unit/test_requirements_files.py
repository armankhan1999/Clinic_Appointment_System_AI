"""requirements.txt and requirements-dev.txt are exported from uv.lock for pip users and must not drift."""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]
EXPORT_COMMANDS = {
    "requirements.txt": "uv export --locked --no-dev --no-emit-project -o requirements.txt",
    "requirements-dev.txt": "uv export --locked --no-emit-project -o requirements-dev.txt",
}
_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==([^\s;\\]+)")
# A package that is not on PyPI (the spaCy model, D-84) is pinned to one wheel file by URL; the wheel's file
# name carries its version, and the hash below still covers the download.
_WHEEL_PIN = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*) @ https://\S+/[A-Za-z0-9_.]+-([^-\s]+)-[^/\s]+\.whl(?:\s|$)"
)


def _entries(file_name: str) -> list[str]:
    """Requirement entries with comments dropped and backslash continuations joined."""
    entries: list[str] = []
    current = ""
    for raw in (BACKEND_DIR / file_name).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        current += " " + line.removesuffix("\\").strip()
        if not line.endswith("\\"):
            entries.append(current.strip())
            current = ""
    if current:
        entries.append(current.strip())
    return entries


def _pins(file_name: str) -> dict[str, str]:
    pins: dict[str, str] = {}
    for entry in _entries(file_name):
        match = _PIN.match(entry) or _WHEEL_PIN.match(entry)
        assert match, f"{file_name}: not an exact '==' or wheel pin: {entry[:80]}"
        pins[re.sub(r"[-_.]+", "-", match[1]).lower()] = match[2]
    return pins


def _locked_versions(*, include_dev: bool) -> dict[str, str]:
    """Every package the project needs according to uv.lock, following extras such as job-queue."""
    lock: dict[str, Any] = tomllib.loads((BACKEND_DIR / "uv.lock").read_text(encoding="utf-8"))
    packages: dict[str, dict[str, Any]] = {package["name"]: package for package in lock["package"]}
    project = packages["clinic"]
    pending: list[dict[str, Any]] = list(project["dependencies"])
    if include_dev:
        pending += project["dev-dependencies"]["dev"]
    seen: set[tuple[str, str | None]] = set()
    while pending:
        dependency = pending.pop()
        name = dependency["name"]
        for extra in [None, *dependency.get("extra", [])]:
            if (name, extra) in seen:
                continue
            seen.add((name, extra))
            package = packages[name]
            if extra is None:
                pending += package.get("dependencies", [])
            else:
                pending += package["optional-dependencies"][extra]
    return {name: packages[name]["version"] for name, _ in seen}


@pytest.mark.parametrize(
    ("file_name", "include_dev"), [("requirements.txt", False), ("requirements-dev.txt", True)]
)
def test_requirement_file_pins_exactly_the_locked_versions(file_name: str, include_dev: bool) -> None:
    hint = f"{file_name} differs from uv.lock; from apps/backend run: {EXPORT_COMMANDS[file_name]}"
    assert _pins(file_name) == _locked_versions(include_dev=include_dev), hint


@pytest.mark.parametrize("file_name", ["requirements.txt", "requirements-dev.txt"])
def test_requirement_file_pins_hashes(file_name: str) -> None:
    """With a hash on every entry, pip installs in hash-checking mode and refuses a tampered download."""
    unhashed = [entry[:60] for entry in _entries(file_name) if "--hash=sha256:" not in entry]
    assert unhashed == []
