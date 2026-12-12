"""Shared helpers for the t1 task generator (epics P1-P8).

Each epic module calls `story(...)` with its tasks in build order. Task ids,
acceptance-criterion ids and same-story dependencies are expanded here, so the
epic modules stay short and the numbering cannot drift.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SOURCE = Path(__file__).resolve().parents[2]
BACKLOG_FILES = [SOURCE / "backlog" / f"part-{p}.json" for p in "abc"]
PART = "t1"
SCOPE_EPICS = ("P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8")

BE_AGENT = "slotsense-backend-engineer"
DB_AGENT = "slotsense-database-engineer"
AI_AGENT = "slotsense-ai-engineer"
INT_AGENT = "slotsense-integration-engineer"
FE_AGENT = "slotsense-frontend-engineer"
UI = "slotsense-ui-designer"
SEC_AGENT = "slotsense-security-engineer"
COMPLIANCE = "slotsense-healthcare-compliance-analyst"
OPS_AGENT = "slotsense-devops-engineer"
QA_AGENT = "slotsense-qa-engineer"

LAYER_AGENT = {
    "BE": BE_AGENT,
    "DB": DB_AGENT,
    "AI": AI_AGENT,
    "INT": INT_AGENT,
    "FE": FE_AGENT,
    "SEC": SEC_AGENT,
    "OPS": OPS_AGENT,
    "QA": QA_AGENT,
}

_LOCAL_DEP = re.compile(r"^T\d{2}$")


def load_stories() -> dict[str, dict[str, Any]]:
    stories: dict[str, dict[str, Any]] = {}
    for path in BACKLOG_FILES:
        data = json.loads(path.read_text(encoding="utf-8"))
        for epic in data["epics"]:
            for s in epic["stories"]:
                stories[s["id"]] = s
    return stories


STORIES = load_stories()
_TASKS: list[dict[str, Any]] = []
_DONE: set[str] = set()


def t(
    layer: str,
    title: str,
    detail: str,
    h: int,
    acs: Any = (),
    deps: tuple[str, ...] | list[str] = (),
    agent: str | None = None,
) -> dict[str, Any]:
    """One build, review or doc task. `acs` are AC numbers; `deps` are T01-style or full ids."""
    return {
        "layer": layer,
        "title": title,
        "detail": detail,
        "estimate_h": h,
        "acs": acs,
        "deps": list(deps),
        "agent": agent,
    }


def qa(title: str, detail: str, h: int, deps: tuple[str, ...] | list[str] = ()) -> dict[str, Any]:
    """The story's single QA task; it always automates every acceptance criterion."""
    return t("QA", title, detail, h, acs="ALL", deps=deps, agent=QA_AGENT)


def story(sid: str, *tasks: dict[str, Any]) -> None:
    if sid in _DONE:
        raise ValueError(f"{sid} defined twice")
    if sid not in STORIES:
        raise KeyError(f"{sid} is not in the backlog")
    ac_count = len(STORIES[sid]["acceptance"])
    for i, task in enumerate(tasks, 1):
        tid = f"{sid}-T{i:02d}"
        if task["acs"] == "ALL":
            acs = [f"{sid}-AC{n}" for n in range(1, ac_count + 1)]
        else:
            for n in task["acs"]:
                if not 1 <= n <= ac_count:
                    raise ValueError(f"{tid}: AC{n} does not exist ({ac_count} criteria)")
            acs = [f"{sid}-AC{n}" for n in task["acs"]]
        deps = []
        for d in task["deps"]:
            deps.append(f"{sid}-{d}" if _LOCAL_DEP.match(d) else d)
        _TASKS.append(
            {
                "id": tid,
                "story": sid,
                "layer": task["layer"],
                "title": task["title"],
                "detail": task["detail"],
                "agent": task["agent"] or LAYER_AGENT[task["layer"]],
                "estimate_h": task["estimate_h"],
                "depends_on": deps,
                "acs": acs,
            }
        )
    _DONE.add(sid)


def all_tasks() -> list[dict[str, Any]]:
    return list(_TASKS)


def defined_stories() -> set[str]:
    return set(_DONE)
