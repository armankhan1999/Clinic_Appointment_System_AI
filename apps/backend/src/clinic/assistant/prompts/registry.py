"""Prompts as versioned files with a content hash and a change log (P6-S05-AC1; backend LLD 9.9).

`<key>/v<NNN>.md` is TOML front matter between `+++` lines, then the text with `$slots`. A released file never
changes: a change to the text, the front matter, or a tool name, description or schema the prompt exposes is
the next version, with an entry in `changes.toml` (scripts/log_prompt_change.py writes it).
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from functools import cache
from importlib import resources
from importlib.resources.abc import Traversable
from string import Template
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from clinic.agent.tools import ToolSpec, tool_json_schema
from clinic.assistant.prompts.routing import ROUTING_KEY, ModelTask, describe

# Filled from the tenant's own settings; tenants never edit prompt text (LLD 9.9).
SLOTS = frozenset({"clinic_name", "today", "time_zone", "phone"})
FILES = resources.files(__package__)
CHANGE_LOG = "changes.toml"


class PromptError(ValueError):
    """A prompt file or its change log cannot be used."""


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class FrontMatter(_Entry):
    task: ModelTask  # its model, timeout and token limit are in routing.models
    temperature: float = Field(ge=0, le=2)
    tools: list[str]
    eval_suites: list[str] = Field(min_length=1)  # must pass before a rollout (P6-S06)


class Change(_Entry):
    key: str
    version: int = Field(ge=1)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")  # the file and the tools it exposes
    author: str = Field(min_length=1, max_length=100)
    date: date
    eval_run: str = Field(min_length=1, max_length=100)  # "pending" until a run exists
    summary: str = Field(min_length=1, max_length=300)


class _ChangeLog(_Entry):
    change: list[Change] = []


@dataclass(frozen=True)
class Prompt:
    key: str
    version: int
    front: FrontMatter
    text: str

    @property
    def version_id(self) -> str:
        return f"{self.key}.v{self.version:03d}"

    def render(self, **slots: str) -> str:
        return Template(self.text).substitute(slots)

    def require_tools(self, specs: Iterable[ToolSpec[Any]]) -> None:
        """The front matter names what the version was evaluated with, so it must be what the model gets."""
        if different := {spec.name for spec in specs} ^ set(self.front.tools):
            raise PromptError(f"{self.version_id} and the tool registry differ in {sorted(different)}")


def parse_prompt(key: str, version: int, source: str) -> Prompt:
    name = f"{key} v{version:03d}"
    before, *rest = source.split("+++\n", 2)
    if before or len(rest) != 2:
        raise PromptError(f"{name} does not start with front matter between two +++ lines")
    try:
        front = FrontMatter.model_validate(tomllib.loads(rest[0]))
    except tomllib.TOMLDecodeError as exc:
        raise PromptError(f"{name} has front matter that is not valid TOML: {exc}") from None
    except ValidationError as exc:
        raise PromptError(f"{name} is not usable: {describe(exc)}") from None
    prompt = Prompt(key, version, front, rest[1].removesuffix("\n"))
    template = Template(prompt.text)
    if not template.is_valid() or not SLOTS.issuperset(template.get_identifiers()):
        raise PromptError(f"{name} has a $ that is not one of the slots {sorted(SLOTS)}")
    return prompt


def _file(key: str, version: int, files: Traversable) -> Traversable:
    suffix = "toml" if key == ROUTING_KEY else "md"
    return files.joinpath(key, f"v{version:03d}.{suffix}")


def _read(key: str, version: int, files: Traversable) -> str:
    file = _file(key, version, files)
    if not file.is_file():
        raise PromptError(f"{key} has no version {version}")
    return file.read_text(encoding="utf-8")  # newlines as \n on every system, so hashes agree


@cache
def load_prompt(key: str, version: int) -> Prompt:
    return parse_prompt(key, version, _read(key, version, FILES))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def hashes(
    key: str, version: int, specs: Iterable[ToolSpec[Any]], files: Traversable = FILES
) -> tuple[str, str]:
    """(file_sha256, content_sha256). The second is what platform.prompt_versions keeps (data LLD 3.2)."""
    source = _read(key, version, files)
    file_sha256 = _sha256(source)
    if key == ROUTING_KEY:
        return file_sha256, file_sha256
    names = set(parse_prompt(key, version, source).front.tools)
    tools = [
        {"name": spec.name, "description": spec.description, "schema": tool_json_schema(spec.args_model)}
        for spec in sorted(specs, key=lambda spec: spec.name)
        if spec.name in names
    ]
    return file_sha256, _sha256(json.dumps({"file": source, "tools": tools}, sort_keys=True))


def read_change_log(files: Traversable = FILES) -> list[Change]:
    try:
        entries = tomllib.loads(files.joinpath(CHANGE_LOG).read_text(encoding="utf-8"))
        return _ChangeLog.model_validate(entries).change
    except tomllib.TOMLDecodeError as exc:
        raise PromptError(f"{CHANGE_LOG} is not valid TOML: {exc}") from None
    except ValidationError as exc:
        raise PromptError(f"{CHANGE_LOG} is not usable: {describe(exc)}") from None


def change_log_problems(specs: Iterable[ToolSpec[Any]], files: Traversable = FILES) -> list[str]:
    """Why the version files and the change log disagree; empty when every version is logged and unchanged.

    A tool is code, not a versioned file, so its description can only be checked against the newest version.
    """
    specs = list(specs)
    logged = {(change.key, change.version): change for change in read_change_log(files)}
    versions = {
        (folder.name, int(file.name[1:4]))
        for folder in files.iterdir()
        if folder.is_dir()
        for file in folder.iterdir()
        if file.name.endswith((".md", ".toml"))
    }
    newest = {key: max(version for k, version in versions if k == key) for key, _ in versions}
    problems = [
        f"{key} v{version:03d} is logged but has no file" for key, version in logged.keys() - versions
    ]
    for key, version in versions:
        name = f"{key} v{version:03d}"
        if (change := logged.get((key, version))) is None:
            problems.append(f"{name} has no entry in {CHANGE_LOG}")
            continue
        file_sha256, content_sha256 = hashes(key, version, specs, files)
        if file_sha256 != change.file_sha256:
            problems.append(f"{name} changed after it was logged: make it v{newest[key] + 1:03d} instead")
        elif version == newest[key] and content_sha256 != change.content_sha256:
            problems.append(f"a tool of {name} changed: add v{version + 1:03d} and run the evaluation suite")
    return sorted(problems)
