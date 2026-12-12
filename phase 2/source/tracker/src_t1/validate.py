"""Validate tracker/tasks-t1.json against tracker/SCHEMA.md and tracker/BRIEF-TASKS.md.

Run: `python tracker/src_t1/validate.py`. Prints problems and exits 1, or prints "CLEAN" and a summary.
Standalone on purpose: it reads only the JSON output and the backlog, not the generator.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]
TASKS_FILE = SOURCE / "tracker" / "tasks-t1.json"
BACKLOG = [SOURCE / "backlog" / f"part-{p}.json" for p in "abc"]
DATA_NOTES = SOURCE / "lld" / "data" / "notes-a.json"
SCOPE = ("P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8")

LAYERS = {"BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC"}
AGENTS = {
    "slotsense-solution-architect", "slotsense-product-owner", "slotsense-backend-engineer",
    "slotsense-database-engineer", "slotsense-ai-engineer", "slotsense-integration-engineer",
    "slotsense-frontend-engineer", "slotsense-ui-designer", "slotsense-security-engineer",
    "slotsense-healthcare-compliance-analyst", "slotsense-devops-engineer", "slotsense-qa-engineer",
}
ESTIMATES = {1, 2, 3, 4, 6, 8, 12, 16}
FIELDS = ["id", "story", "layer", "title", "detail", "agent", "estimate_h", "depends_on", "acs"]
RELEASE_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3}
MARKETING = ("world-class", "seamless", "robust", "cutting-edge", "leverage", "best-in-class", "state-of-the-art")
LAYER_AGENTS = {
    "QA": {"slotsense-qa-engineer"},
    "SEC": {"slotsense-security-engineer", "slotsense-healthcare-compliance-analyst"},
    "DB": {"slotsense-database-engineer"},
    "OPS": {"slotsense-devops-engineer"},
    "AI": {"slotsense-ai-engineer"},
    "INT": {"slotsense-integration-engineer"},
    "BE": {"slotsense-backend-engineer"},
    "FE": {"slotsense-frontend-engineer", "slotsense-ui-designer"},
}
# Stories that need a SEC review by the brief's rule (identity, sessions, money, personal or health data,
# files, webhooks, tenant isolation or AI) although their backlog layers do not list SEC.
EXTRA_SEC = {
    "P1-S08", "P1-S09", "P1-S10", "P2-S05", "P2-S06", "P2-S08", "P2-S09", "P3-S03", "P4-S01", "P4-S02",
    "P4-S06", "P4-S07", "P5-S01", "P5-S08", "P6-S02", "P6-S05", "P6-S06", "P6-S07", "P6-S08", "P8-S04",
}
# Stories that need a DOC task by the brief's rule (public API, runbook, tenant setting or .env.example change)
# although their backlog layers do not list DOC.
EXTRA_DOC = {
    "P1-S03", "P1-S06", "P1-S08", "P1-S09", "P2-S01", "P2-S02", "P2-S03", "P2-S05", "P2-S06", "P2-S07",
    "P2-S08", "P2-S11", "P3-S01", "P3-S02", "P3-S04", "P3-S05", "P3-S06", "P3-S07", "P3-S08", "P3-S09",
    "P4-S02", "P4-S03", "P4-S04", "P4-S06", "P4-S07", "P5-S01", "P5-S07", "P5-S08", "P6-S01", "P6-S04",
    "P6-S05", "P6-S07", "P6-S08", "P7-S01", "P7-S10", "P8-S01", "P8-S02", "P8-S03", "P8-S04", "P8-S05",
    "P8-S06", "P8-S07",
}


def load_backlog() -> tuple[dict, dict]:
    stories, epic_of = {}, {}
    for path in BACKLOG:
        data = json.loads(path.read_text(encoding="utf-8"))
        for epic in data["epics"]:
            for s in epic["stories"]:
                stories[s["id"]] = s
                epic_of[s["id"]] = epic["id"]
    return stories, epic_of


def main() -> int:
    try:
        doc = json.loads(TASKS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"FAIL: cannot read {TASKS_FILE}: {exc}")
        return 1
    errors, warnings, summary = check(doc)
    for w in warnings:
        print("warning:", w)
    if errors:
        for e in errors:
            print("ERROR:", e)
        print(f"FAIL: {len(errors)} errors")
        return 1
    print("\n".join(summary))
    return 0


def check(doc: dict) -> tuple[list[str], list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    stories, epic_of = load_backlog()
    scope = {sid for sid, e in epic_of.items() if e in SCOPE}

    if set(doc) != {"part", "tasks"} or doc.get("part") != "t1":
        errors.append("top level must be exactly {'part': 't1', 'tasks': [...]}")
    tasks = doc.get("tasks", [])
    by_id: dict[str, dict] = {}
    by_story: dict[str, list[dict]] = defaultdict(list)

    for x in tasks:
        tid = x.get("id", "?")
        if list(x.keys()) != FIELDS:
            errors.append(f"{tid}: fields must be {FIELDS} in order, got {list(x.keys())}")
            continue
        if tid in by_id:
            errors.append(f"{tid}: duplicate id")
        by_id[tid] = x
        sid = x["story"]
        if sid not in scope:
            errors.append(f"{tid}: story {sid} is not in scope P1-P8")
            continue
        if not re.fullmatch(rf"{re.escape(sid)}-T\d{{2}}", tid):
            errors.append(f"{tid}: id must be <story>-Tnn")
        by_story[sid].append(x)
        if x["layer"] not in LAYERS:
            errors.append(f"{tid}: bad layer {x['layer']}")
        if x["agent"] not in AGENTS:
            errors.append(f"{tid}: bad agent {x['agent']}")
        elif x["layer"] in LAYER_AGENTS and x["agent"] not in LAYER_AGENTS[x["layer"]]:
            errors.append(f"{tid}: agent {x['agent']} does not match layer {x['layer']}")
        if not isinstance(x["estimate_h"], int) or x["estimate_h"] not in ESTIMATES:
            errors.append(f"{tid}: estimate {x['estimate_h']} not in {sorted(ESTIMATES)}")
        for f in ("title", "detail"):
            if not isinstance(x[f], str) or not x[f].strip():
                errors.append(f"{tid}: empty {f}")
        if isinstance(x["detail"], str):
            if "Done when:" not in x["detail"]:
                errors.append(f"{tid}: detail must end with a 'Done when: ...' sentence")
            elif x["detail"].count("Done when:") != 1:
                errors.append(f"{tid}: more than one 'Done when:'")
            text = (x["title"] + " " + x["detail"]).lower()
            for word in MARKETING:
                if word in text:
                    errors.append(f"{tid}: marketing word '{word}'")
        if not isinstance(x["depends_on"], list) or not isinstance(x["acs"], list):
            errors.append(f"{tid}: depends_on and acs must be lists")
            continue
        n_ac = len(stories[sid]["acceptance"])
        valid_acs = {f"{sid}-AC{i}" for i in range(1, n_ac + 1)}
        for ac in x["acs"]:
            if ac not in valid_acs:
                errors.append(f"{tid}: acceptance criterion {ac} is not one of {sid}'s")
        if len(set(x["acs"])) != len(x["acs"]):
            errors.append(f"{tid}: duplicate acs")
        if x["layer"] != "QA" and not x["acs"]:
            errors.append(f"{tid}: build task lists no acceptance criterion")

    # Per-story rules.
    for sid in sorted(scope):
        group = sorted(by_story.get(sid, []), key=lambda x: x["id"])
        if not group:
            errors.append(f"{sid}: no tasks")
            continue
        expected = [f"{sid}-T{i:02d}" for i in range(1, len(group) + 1)]
        if [x["id"] for x in group] != expected:
            errors.append(f"{sid}: ids not sequential: {[x['id'] for x in group]}")
        layers = Counter(x["layer"] for x in group)
        if layers["QA"] != 1:
            errors.append(f"{sid}: needs exactly one QA task, has {layers['QA']}")
        elif group[-1]["layer"] != "QA":
            warnings.append(f"{sid}: QA task is not last")
        for layer in stories[sid]["layers"]:
            if layers[layer] == 0:
                errors.append(f"{sid}: lists layer {layer} but has no {layer} task")
        if ("SEC" in stories[sid]["layers"] or sid in EXTRA_SEC) and layers["SEC"] == 0:
            errors.append(f"{sid}: needs a SEC review task")
        if ("DOC" in stories[sid]["layers"] or sid in EXTRA_DOC) and layers["DOC"] == 0:
            errors.append(f"{sid}: needs a DOC task")
        n_ac = len(stories[sid]["acceptance"])
        all_acs = {f"{sid}-AC{i}" for i in range(1, n_ac + 1)}
        build_acs = {ac for x in group if x["layer"] != "QA" for ac in x["acs"]}
        code_acs = {ac for x in group if x["layer"] not in ("QA", "DOC") for ac in x["acs"]}
        qa_acs = {ac for x in group if x["layer"] == "QA" for ac in x["acs"]}
        for ac in sorted(all_acs - build_acs):
            errors.append(f"{sid}: {ac} is not covered by any build task")
        for ac in sorted(build_acs - code_acs):
            warnings.append(f"{sid}: {ac} is built only by a DOC task (a document is the deliverable)")
        for ac in sorted(all_acs - qa_acs):
            errors.append(f"{sid}: {ac} is not in the QA task")
        if not 3 <= len(group) <= 12:
            warnings.append(f"{sid}: {len(group)} tasks (typical 3-8)")

    # Dependencies: resolution, release order, in-scope story ids, cycles.
    def release_of(sid: str) -> int:
        return RELEASE_ORDER[stories[sid]["release"]]

    # Other parts' task files (UPDATE-PASS.md section 2): cross-part dependencies name exact task ids.
    others: dict[str, dict] = {}
    for path in sorted(TASKS_FILE.parent.glob("tasks-t*.json")):
        if path.name == TASKS_FILE.name:
            continue
        for o in json.loads(path.read_text(encoding="utf-8")).get("tasks", []):
            others[o["id"]] = o
    all_by_story: dict[str, list[str]] = defaultdict(list)
    for o in others.values():
        all_by_story[o["story"]].append(o["id"])
    for x in tasks:
        all_by_story[x["story"]].append(x["id"])

    graph: dict[str, set[str]] = defaultdict(set)
    for x in tasks:
        tid, sid = x["id"], x["story"]
        for d in x["depends_on"]:
            if d == tid:
                errors.append(f"{tid}: depends on itself")
            elif d in by_id or d in others:
                dsid = (by_id.get(d) or others[d])["story"]
                if release_of(dsid) > release_of(sid):
                    errors.append(f"{tid}: depends on {d} in a later release ({stories[dsid]['release']} > {stories[sid]['release']})")
                graph[tid].add(d)
            elif d in stories:
                if d in scope:
                    errors.append(f"{tid}: uses story id {d} inside scope; use task ids")
                else:
                    errors.append(f"{tid}: uses story id {d} from another part; name the exact task ids it needs")
                graph[tid].update(all_by_story.get(d, []))
            else:
                errors.append(f"{tid}: dependency {d} does not resolve")
    # Merged graph: other parts' tasks with their own dependencies (a story id means all its tasks).
    for o in others.values():
        for d in o["depends_on"]:
            graph[o["id"]].update([d] if (d in others or d in by_id) else all_by_story.get(d, []))
    mine = set(by_id)
    color: dict[str, int] = {}
    cycles_mine: list[str] = []

    def visit(node: str, path: list[str]) -> None:
        color[node] = 1
        for nxt in graph.get(node, ()):
            c = color.get(nxt, 0)
            if c == 1 and nxt in path:
                cyc = path[path.index(nxt):] + [nxt]
                if mine.intersection(cyc):
                    cycles_mine.append("cycle: " + " -> ".join(cyc))
            elif c == 0:
                visit(nxt, path + [nxt])
        color[node] = 2

    sys.setrecursionlimit(50000)
    for node in list(graph):
        if color.get(node, 0) == 0:
            visit(node, [node])
    errors.extend(sorted(set(cycles_mine)))

    # Canonical table names (coordinator message, data LLD 3.18).
    aliases = json.loads(DATA_NOTES.read_text(encoding="utf-8"))["aliases"]
    for x in tasks:
        for alias in aliases:
            if re.search(rf"`(?:[a-z_]+\.)?{alias}`", x["detail"]):
                errors.append(f"{x['id']}: alias table name `{alias}`; use `{aliases[alias]}`")

    summary: list[str] = []
    if not errors:
        hours = sum(x["estimate_h"] for x in tasks)
        summary.append(f"CLEAN: {len(tasks)} tasks, {len(by_story)} stories, {hours} h, every criterion covered, no cycles")
        for label, key in (("layer", lambda x: x["layer"]), ("agent", lambda x: x["agent"]),
                           ("release", lambda x: stories[x["story"]]["release"]), ("epic", lambda x: x["story"][:2])):
            count, hrs = Counter(), Counter()
            for x in tasks:
                count[key(x)] += 1
                hrs[key(x)] += x["estimate_h"]
            summary.append(f"by {label}: " + "; ".join(f"{k} {count[k]} tasks {hrs[k]} h" for k in sorted(count)))
    return errors, warnings, summary


if __name__ == "__main__":
    sys.exit(main())
