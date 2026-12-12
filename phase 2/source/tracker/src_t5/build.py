"""Build tracker/tasks-t5.json from the epic modules (run: python build.py)."""

from __future__ import annotations

import importlib
import json
import re
import sys

from common import PART, SP, Story

MODULES = ["e13_a", "e13_b", "e14_a", "e14_b", "e15_a", "e15_b", "e15_c", "e16_a", "e16_b", "e17_a", "e17_b"]
STORY_RE = re.compile(r"^(E\d{2}|P\d)-S\d{2}$")
TASK_RE = re.compile(r"^(E\d{2}|P\d)-S\d{2}-T\d{2}$")
# Story-level dependencies are allowed only where a task truly needs every task of that story (none today).
WHOLE_STORY_DEPS: set[str] = set()


def load_backlog() -> dict[str, dict]:
    stories: dict[str, dict] = {}
    for name in ("part-a.json", "part-b.json", "part-c.json"):
        data = json.loads((SP / "backlog" / name).read_text(encoding="utf-8"))
        for epic in data["epics"]:
            for st in epic["stories"]:
                stories[st["id"]] = st
    return stories


def collect() -> list[Story]:
    out: list[Story] = []
    for mod_name in MODULES:
        try:
            mod = importlib.import_module(mod_name)
        except ModuleNotFoundError as exc:
            if exc.name == mod_name:
                print(f"skip: module {mod_name} not written yet", file=sys.stderr)
                continue
            raise
        out.extend(fn() for fn in mod.STORIES)
    return out


def build() -> dict:
    backlog = load_backlog()
    stories = collect()
    ids: dict[tuple[str, str], str] = {}
    for st in stories:
        for n, task in enumerate(st.tasks, start=1):
            ids[(st.sid, task["key"])] = f"{st.sid}-T{n:02d}"

    tasks: list[dict] = []
    for st in stories:
        n_acs = len(backlog[st.sid]["acceptance"])
        for task in st.tasks:
            deps: list[str] = []
            for dep in task["deps"]:
                if ":" in dep:
                    sid, key = dep.split(":", 1)
                    if (sid, key) not in ids:
                        raise KeyError(f"{st.sid}/{task['key']}: unknown dependency {dep}")
                    deps.append(ids[(sid, key)])
                elif TASK_RE.match(dep):
                    deps.append(dep)
                elif STORY_RE.match(dep):
                    if dep not in WHOLE_STORY_DEPS:
                        raise ValueError(f"{st.sid}/{task['key']}: story dependency {dep}: name the exact task id")
                    deps.append(dep)
                else:
                    if (st.sid, dep) not in ids:
                        raise KeyError(f"{st.sid}/{task['key']}: unknown local dependency {dep}")
                    deps.append(ids[(st.sid, dep)])
            deps = list(dict.fromkeys(deps))
            acs = list(range(1, n_acs + 1)) if task["acs"] == "all" else list(task["acs"])
            tasks.append(
                {
                    "id": ids[(st.sid, task["key"])],
                    "story": st.sid,
                    "layer": task["layer"],
                    "title": task["title"],
                    "detail": task["detail"],
                    "agent": task["agent"],
                    "estimate_h": task["estimate_h"],
                    "depends_on": deps,
                    "acs": [f"{st.sid}-AC{i}" for i in acs],
                }
            )
    return {"part": PART, "tasks": tasks}


def main() -> None:
    doc = build()
    out = SP / "tracker" / f"tasks-{PART}.json"
    out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out} with {len(doc['tasks'])} tasks")


if __name__ == "__main__":
    main()
