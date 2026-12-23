"""P6-S05-T01 (P6-S05-AC1): a changed prompt is a new version, and the change log names its author and its
evaluation run. `test_every_version_is_logged_and_unchanged` is the check that stops a merge.
"""

import shutil
import tomllib
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

import log_prompt_change
from clinic.agent.prompt import ACTIVE_PROMPT, build_system_prompt
from clinic.agent.tools import ToolRegistry, ToolSpec, build_registry
from clinic.assistant.prompts.registry import (
    CHANGE_LOG,
    FILES,
    PromptError,
    change_log_problems,
    hashes,
    parse_prompt,
    read_change_log,
)
from clinic.assistant.prompts.routing import ACTIVE_ROUTING_VERSION, ROUTING_KEY
from clinic.assistant.wiring import chat_registry
from clinic.runtime import build_bot_runtime

from .test_agent_parts import VIEW
from .test_config import make_settings

TOOLS = build_registry().specs
# What the chat sends with each prompt: Phase 1's tools and the knowledge subgraph's.
CHAT_TOOLS = chat_registry().specs
V1 = "booking/v001.md"
V2 = "booking/v002.md"
PROMPT_FILE = """+++
task = "patient_turn"
temperature = 0.2
tools = ["list_doctors"]
eval_suites = ["core"]
+++
Help the patients of $clinic_name.
"""


def test_every_version_is_logged_and_unchanged() -> None:
    assert change_log_problems(CHAT_TOOLS) == []


def test_the_versions_the_bot_runs_are_logged() -> None:
    logged = {(change.key, change.version) for change in read_change_log()}
    assert logged >= {(ACTIVE_PROMPT.key, ACTIVE_PROMPT.version), (ROUTING_KEY, ACTIVE_ROUTING_VERSION)}


def test_the_prompt_is_filled_from_the_tenants_settings_and_names_its_version() -> None:
    prompt = build_system_prompt(VIEW, date(2030, 1, 9))
    assert prompt.text.startswith(
        "You are the appointment assistant for Demo Family Clinic. Today is Wednesday, 9 January 2030. "
        "The clinic's time zone is Asia/Kolkata.\n\nScope\n"
    )
    assert VIEW.phone in prompt.text
    assert "$" not in prompt.text
    assert (prompt.version_id, prompt.temperature) == ("booking.v002", 0.2)


# ---- what makes a new version ----------------------------------------------------------------------


@pytest.fixture
def files(tmp_path: Path) -> Path:
    """The repository's prompt folder, to change as a pull request would."""
    root = tmp_path / "prompts"
    shutil.copytree(str(FILES), root, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    return root


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


@pytest.mark.parametrize(
    ("file", "old", "new", "expected"),
    [
        (V1, "Politely decline", "Decline", "booking v001 changed after it was logged: make it v003 instead"),
        (
            V1,
            "temperature = 0.2",
            "temperature = 0.3",
            "booking v001 changed after it was logged: make it v003 instead",
        ),
        (
            "routing.models/v001.toml",
            "timeout_seconds = 8",
            "timeout_seconds = 9",
            "routing.models v001 changed after it was logged: make it v003 instead",
        ),
    ],
)
def test_editing_a_logged_version_is_refused(
    files: Path, file: str, old: str, new: str, expected: str
) -> None:
    """The next version to add is the one after the newest logged, not after the edited one."""
    edit(files / file, old, new)
    [problem] = change_log_problems(CHAT_TOOLS, files)
    assert problem.endswith(expected)


class OtherArgs(BaseModel):
    doctor: str


@pytest.mark.parametrize(
    "changed",
    [
        pytest.param(replace(TOOLS[0], description="List doctors."), id="description"),
        pytest.param(replace(TOOLS[0], args_model=OtherArgs), id="schema"),
        pytest.param(replace(TOOLS[0], name="find_doctors"), id="name"),
    ],
)
def test_changing_a_tool_needs_a_new_prompt_version(changed: ToolSpec[Any]) -> None:
    tools = [changed, *TOOLS[1:]]
    # list_doctors is in both prompts that name it (the knowledge subgraph finds a doctor for get_fee).
    assert change_log_problems(tools) == [
        "a tool of booking v002 changed: add v003 and run the evaluation suite",
        "a tool of knowledge v001 changed: add v002 and run the evaluation suite",
    ]


def test_a_new_version_needs_an_entry_with_its_author_and_evaluation_run(
    files: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """P6-S05-AC1 from edit to merge: new file, refused; logged, accepted under its new version id."""
    (files / "booking/v003.md").write_text((files / V2).read_text(encoding="utf-8"), encoding="utf-8")
    edit(files / "booking/v003.md", "Politely decline", "Decline")
    assert change_log_problems(CHAT_TOOLS, files) == [f"booking v003 has no entry in {CHANGE_LOG}"]

    added = ["--author", 'Asha "QA" Rao', "--eval-run", "AEV-PROD-08", "--summary", "Shorter refusal"]
    assert log_prompt_change.main(["booking", "3", *added], files=files) == 0
    assert "logged booking v003" in capsys.readouterr().out

    assert change_log_problems(CHAT_TOOLS, files) == []
    entry = read_change_log(files)[-1]
    assert (entry.key, entry.version, entry.eval_run) == ("booking", 3, "AEV-PROD-08")
    assert (entry.author, entry.summary) == ('Asha "QA" Rao', "Shorter refusal")
    assert (entry.file_sha256, entry.content_sha256) == hashes("booking", 3, CHAT_TOOLS, files)


def test_a_tool_change_is_settled_by_the_new_version_alone(files: Path) -> None:
    """The old version stays in the image for a rollback; its entry is history and is not rewritten."""
    shutil.copy(files / V2, files / "booking/v003.md")
    added = ["--author", "Asha", "--eval-run", "pending", "--summary", "Same text, new tools"]
    assert log_prompt_change.main(["booking", "3", *added], files=files) == 0
    log = files / CHANGE_LOG
    entries = tomllib.loads(log.read_text(encoding="utf-8"))["change"]
    edit(log, entries[0]["content_sha256"], "0" * 64)
    assert change_log_problems(CHAT_TOOLS, files) == []


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["booking", "2"], "the next version of booking to log is 3, not 2"),
        (["booking", "4"], "the next version of booking to log is 3, not 4"),
        (["booking", "3"], "booking has no version 3"),
        (["router", "1"], "router has no version 1"),
    ],
)
def test_the_script_refuses_what_it_cannot_log(
    files: Path, capsys: pytest.CaptureFixture[str], argv: list[str], message: str
) -> None:
    before = (files / CHANGE_LOG).read_text(encoding="utf-8")
    added = ["--author", "A", "--eval-run", "pending", "--summary", "s"]
    assert log_prompt_change.main([*argv, *added], files=files) == 1
    assert message in capsys.readouterr().err
    assert (files / CHANGE_LOG).read_text(encoding="utf-8") == before


def test_an_entry_without_its_file_is_a_problem(files: Path) -> None:
    (files / V1).unlink()
    assert change_log_problems(CHAT_TOOLS, files) == ["booking v001 is logged but has no file"]


@pytest.mark.parametrize("field", ["author", "eval_run", "file_sha256"])
def test_an_entry_must_be_complete(files: Path, field: str) -> None:
    lines = (files / CHANGE_LOG).read_text(encoding="utf-8").splitlines(keepends=True)
    first = next(i for i, line in enumerate(lines) if line.startswith(f"{field} ="))
    (files / CHANGE_LOG).write_text("".join(lines[:first] + lines[first + 1 :]), encoding="utf-8")
    with pytest.raises(PromptError, match=field):
        change_log_problems(CHAT_TOOLS, files)


# ---- a file that cannot be used --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("+++\ntask", "task", "front matter"),
        ('["core"]\n+++', '["core"]', "front matter"),
        ('"patient_turn"', '"triage"', "task"),
        ("temperature = 0.2", "temperature = 3.0", "temperature"),
        ("temperature = 0.2", "temperature", "TOML"),
        ('eval_suites = ["core"]\n', "", "eval_suites"),
        ("$clinic_name", "$patient_name", "slots"),
        ("$clinic_name", "$ 5", "slots"),
    ],
)
def test_an_unusable_prompt_file_is_refused_by_name(old: str, new: str, message: str) -> None:
    assert old in PROMPT_FILE
    with pytest.raises(PromptError, match=rf"booking v007.*{message}"):
        parse_prompt("booking", 7, PROMPT_FILE.replace(old, new, 1))


def test_the_bot_does_not_start_when_the_prompt_and_the_tools_differ(monkeypatch: pytest.MonkeyPatch) -> None:
    """The version was evaluated with exactly the tools its front matter names."""
    monkeypatch.setattr("clinic.runtime.build_registry", lambda: ToolRegistry(TOOLS[1:]))
    with pytest.raises(
        PromptError, match=r"booking\.v002 and the tool registry differ in \['list_doctors'\]"
    ):
        build_bot_runtime(make_settings())
