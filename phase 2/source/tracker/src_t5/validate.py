"""Validate tracker/tasks-t5.json against SCHEMA.md, BRIEF-TASKS.md and UPDATE-PASS.md.

Run: python validate.py [path-to-tasks-t5.json]
"""

from __future__ import annotations

import json
import pathlib
import re
import sys
from collections import defaultdict

from common import AGENTS, EPICS, ESTIMATES, LAYERS, PART, SP

FIELDS = ["id", "story", "layer", "title", "detail", "agent", "estimate_h", "depends_on", "acs"]
ROUTING = {
    "DB": {"slotsense-database-engineer"},
    "BE": {"slotsense-backend-engineer"},
    "FE": {"slotsense-frontend-engineer", "slotsense-ui-designer"},
    "AI": {"slotsense-ai-engineer"},
    "INT": {"slotsense-integration-engineer"},
    "OPS": {"slotsense-devops-engineer"},
    "SEC": {"slotsense-security-engineer", "slotsense-healthcare-compliance-analyst"},
    "QA": {"slotsense-qa-engineer"},
    "DOC": {
        "slotsense-backend-engineer",
        "slotsense-devops-engineer",
        "slotsense-product-owner",
        "slotsense-solution-architect",
        "slotsense-integration-engineer",
        "slotsense-ai-engineer",
    },
}
BUILD_LAYERS = {"BE", "FE", "DB", "AI", "INT", "OPS"}
BANNED = ("seamless", "robust", "world-class", "cutting-edge", "leverage", "best-in-class", "state-of-the-art")
RELEASE_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3}
ENDPOINT_RE = re.compile(r"`(GET|POST|PUT|PATCH|DELETE) /api/")
ID_RE = re.compile(r"^((?:E\d{2}|P\d)-S\d{2})-T(\d{2})$")
STORY_RE = re.compile(r"^(E\d{2}|P\d)-S\d{2}$")
WHOLE_STORY_DEPS: set[str] = set()  # story-level dependencies allowed on purpose (none)
STALE_NAMES = (  # names retired by PO-CHANGES.md and RENAMES.md; they must not come back
    "ENTITLEMENT_REQUIRED",
    "whatsapp.utility.",
    "sms.reminder",
    "sms.journey",
    "documents.delivered",
    "`video.minutes`",
    "documents.storage_mb",
    "supersedes_id` and status",
    "pairing-code entry page",
)


def main() -> int:
    errors: list[str] = []
    backlog: dict[str, dict] = {}
    for name in ("part-a.json", "part-b.json", "part-c.json"):
        data = json.loads((SP / "backlog" / name).read_text(encoding="utf-8"))
        for epic in data["epics"]:
            for st in epic["stories"]:
                backlog[st["id"]] = st
    scope = {sid: st for sid, st in backlog.items() if sid.split("-")[0] in EPICS}

    others: dict[str, dict] = {}
    other_by_story: dict[str, list[str]] = defaultdict(list)
    for f in sorted((SP / "tracker").glob("tasks-t*.json")):
        if f.name == f"tasks-{PART}.json":
            continue
        for t in json.loads(f.read_text(encoding="utf-8"))["tasks"]:
            others[t["id"]] = t
            other_by_story[t["story"]].append(t["id"])

    path = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else SP / "tracker" / f"tasks-{PART}.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"FAIL: cannot read {path}: {exc}")
        return 1
    if set(doc) != {"part", "tasks"} or doc.get("part") != PART:
        errors.append("top level must be exactly {part, tasks} with part t5")
    tasks = doc.get("tasks", [])
    by_id: dict[str, dict] = {}
    by_story: dict[str, list[dict]] = defaultdict(list)
    seen_order: list[str] = []

    for t in tasks:
        tid = t.get("id", "?")
        if list(t) != FIELDS:
            errors.append(f"{tid}: fields must be exactly {FIELDS} in order, got {list(t)}")
            continue
        m = ID_RE.match(tid)
        if not m or m.group(1) != t["story"]:
            errors.append(f"{tid}: id does not match story {t['story']}")
            continue
        if tid in by_id:
            errors.append(f"{tid}: duplicate id")
        by_id[tid] = t
        if t["story"] not in scope:
            errors.append(f"{tid}: story {t['story']} is not in scope {EPICS}")
        if not seen_order or seen_order[-1] != t["story"]:
            if t["story"] in seen_order:
                errors.append(f"{tid}: tasks of {t['story']} are not contiguous")
            seen_order.append(t["story"])
        by_story[t["story"]].append(t)
        if t["layer"] not in LAYERS:
            errors.append(f"{tid}: layer {t['layer']} not allowed")
        if t["agent"] not in AGENTS.values():
            errors.append(f"{tid}: agent {t['agent']} not allowed")
        elif t["agent"] not in ROUTING.get(t["layer"], set()):
            errors.append(f"{tid}: agent {t['agent']} does not match layer {t['layer']} routing")
        if t["estimate_h"] not in ESTIMATES or not isinstance(t["estimate_h"], int):
            errors.append(f"{tid}: estimate {t['estimate_h']} not allowed")
        if not isinstance(t["title"], str) or not t["title"].strip() or len(t["title"]) > 160:
            errors.append(f"{tid}: title empty or longer than 160 characters")
        det = t["detail"]
        if not isinstance(det, str) or "Done when:" not in det or not det.rstrip().endswith("."):
            errors.append(f"{tid}: detail must contain 'Done when:' and end with a full stop")
        low = (t["title"] + " " + det).lower()
        for word in BANNED:
            if word in low:
                errors.append(f"{tid}: banned word '{word}'")
        for stale in STALE_NAMES:
            if stale in t["title"] + " " + det:
                errors.append(f"{tid}: retired name '{stale}' (PO-CHANGES or RENAMES)")
        if not isinstance(t["depends_on"], list) or not isinstance(t["acs"], list):
            errors.append(f"{tid}: depends_on and acs must be lists")

    # published ids are never renumbered or deleted; new ones are appended
    baseline_path = pathlib.Path(__file__).with_name("baseline_ids.json")
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))["ids"]
    base_max: dict[str, int] = defaultdict(int)
    for bid in baseline:
        m = ID_RE.match(bid)
        base_max[m.group(1)] = max(base_max[m.group(1)], int(m.group(2)))
        if bid not in by_id:
            errors.append(f"{bid}: published id was deleted or renumbered")

    # numbering, layers, QA, SEC, DOC, AC coverage
    for sid, st in scope.items():
        items = by_story.get(sid, [])
        if not items:
            errors.append(f"{sid}: no tasks")
            continue
        nums = [int(ID_RE.match(t["id"]).group(2)) for t in items]
        if nums != list(range(1, len(items) + 1)):
            errors.append(f"{sid}: ids not sequential from T01: {nums}")
        layers = [t["layer"] for t in items]
        qa = [t for t in items if t["layer"] == "QA"]
        if len(qa) != 1:
            errors.append(f"{sid}: needs exactly one QA task, has {len(qa)}")
        for lay in st["layers"]:
            if lay not in layers:
                errors.append(f"{sid}: listed layer {lay} has no task")
        if "SEC" not in layers:
            errors.append(f"{sid}: SEC review task required (every story in t5 touches tenant isolation or personal data)")
        api_change = any(ENDPOINT_RE.search(t["detail"]) for t in items if t["layer"] in BUILD_LAYERS)
        if api_change and "DOC" not in layers:
            errors.append(f"{sid}: changes an API but has no DOC task")
        all_acs = [f"{sid}-AC{i}" for i in range(1, len(st["acceptance"]) + 1)]
        for t in items:
            for ac in t["acs"]:
                if ac not in all_acs:
                    errors.append(f"{t['id']}: unknown criterion {ac}")
            if not t["acs"]:
                errors.append(f"{t['id']}: acs is empty")
        built = {ac for t in items if t["layer"] in BUILD_LAYERS for ac in t["acs"]}
        for ac in all_acs:
            if ac not in built:
                errors.append(f"{sid}: {ac} is not covered by any build task")
        if qa and sorted(qa[0]["acs"]) != sorted(all_acs):
            errors.append(f"{sid}: QA task must automate every criterion")

    # dependencies: exact task ids, release order, cycles (across all parts)
    def story_of(dep: str) -> str | None:
        if dep in by_id:
            return by_id[dep]["story"]
        if dep in others:
            return others[dep]["story"]
        if STORY_RE.match(dep) and dep in backlog:
            return dep
        return None

    story_deps = 0
    for tid, t in by_id.items():
        rel = RELEASE_ORDER[backlog[t["story"]]["release"]]
        for dep in t["depends_on"]:
            if dep == tid:
                errors.append(f"{tid}: depends on itself")
                continue
            dep_story = story_of(dep)
            if dep_story is None:
                errors.append(f"{tid}: dependency {dep} does not resolve to a task id in any part")
                continue
            if STORY_RE.match(dep):
                story_deps += 1
                if dep not in WHOLE_STORY_DEPS:
                    errors.append(f"{tid}: story-level dependency {dep}; name the exact task id")
            if RELEASE_ORDER[backlog[dep_story]["release"]] > rel:
                errors.append(f"{tid}: depends on {dep} from a later release ({backlog[dep_story]['release']})")

    graph: dict[str, list[str]] = defaultdict(list)
    all_tasks = {**others, **by_id}
    for tid, t in all_tasks.items():
        for dep in t["depends_on"]:
            if dep in all_tasks:
                graph[tid].append(dep)
            elif STORY_RE.match(dep):
                graph[tid].extend(other_by_story.get(dep, []))
                graph[tid].extend(x["id"] for x in by_story.get(dep, []))

    index: dict[str, int] = {}
    low_link: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    counter = [0]
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:  # iterative Tarjan
        work = [(v, iter(graph.get(v, [])))]
        index[v] = low_link[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        while work:
            node, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low_link[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(graph.get(w, []))))
                    advanced = True
                    break
                if w in on_stack:
                    low_link[node] = min(low_link[node], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low_link[parent] = min(low_link[parent], low_link[node])
            if low_link[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                if len(comp) > 1:
                    sccs.append(comp)

    for node in list(all_tasks):
        if node not in index:
            strongconnect(node)
    for comp in sccs:
        mine = sorted(x for x in comp if x in by_id)
        if mine:
            errors.append(f"cycle across parts involving {', '.join(mine)} (with {len(comp) - len(mine)} other tasks)")

    # every build and SEC task of a story must be finished before its QA task (transitively)
    def upstream(tid: str) -> set[str]:
        seen: set[str] = set()
        todo = [tid]
        while todo:
            for dep in graph.get(todo.pop(), []):
                if dep not in seen:
                    seen.add(dep)
                    todo.append(dep)
        return seen

    for sid, items in by_story.items():
        qa_ids = [t["id"] for t in items if t["layer"] == "QA"]
        if len(qa_ids) != 1:
            continue
        before = upstream(qa_ids[0])
        for t in items:
            if t["layer"] not in ("QA", "DOC") and t["id"] not in before:
                errors.append(f"{t['id']}: not upstream of the story's QA task {qa_ids[0]}")

    if errors:
        print(f"FAIL: {len(errors)} problem(s)")
        for e in errors:
            print(" -", e)
        return 1
    hours = sum(t["estimate_h"] for t in tasks)
    added = [t["id"] for t in tasks if int(ID_RE.match(t["id"]).group(2)) > base_max[t["story"]]]
    print(
        f"CLEAN: {len(tasks)} tasks, {len(by_story)} stories, {hours} h, every criterion covered, "
        f"{story_deps} story-level dependencies, no cycles across parts, {len(added)} task(s) added since "
        f"publication ({', '.join(added) or 'none'}), no published id lost"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
