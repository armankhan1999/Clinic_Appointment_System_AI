"""Validate tracker/tasks-t3.json against tracker/SCHEMA.md and BRIEF-TASKS.md.

Prints a summary and exits 1 on any error.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common import AGENTS, ESTIMATES, LAYERS  # noqa: E402

TRACKER = HERE.parent
SOURCE = TRACKER.parent
TASKS = TRACKER / "tasks-t3.json"
BACKLOG = [SOURCE / "backlog" / f"part-{p}.json" for p in "abc"]
SCOPE_EPICS = {"E04", "E06", "E07", "E08"}
KEYS = {"id", "story", "layer", "title", "detail", "agent", "estimate_h", "depends_on", "acs"}
RELEASE_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3}

# Judgement: no SEC review for settings stories that hold no personal data, identity, money, files or AI.
SEC_NOT_REQUIRED = {"E06-S10", "E07-S10"}
# Judgement: no DOC task where the story changes no API, runbook, tenant setting or .env.example.
DOC_NOT_REQUIRED = {"E06-S04", "E06-S05", "E07-S05", "E04-S11"}

AGENT_BY_LAYER = {
    "DB": {"slotsense-database-engineer"},
    "BE": {"slotsense-backend-engineer"},
    "AI": {"slotsense-ai-engineer"},
    "INT": {"slotsense-integration-engineer"},
    "OPS": {"slotsense-devops-engineer"},
    "SEC": {"slotsense-security-engineer", "slotsense-healthcare-compliance-analyst"},
    "QA": {"slotsense-qa-engineer"},
    "FE": {"slotsense-ui-designer", "slotsense-frontend-engineer"},
    "DOC": AGENTS - {"slotsense-qa-engineer", "slotsense-ui-designer", "slotsense-frontend-engineer"},
}

# Non-canonical table names (data LLD 3.18 and the coordinator's list); details must not use them.
ALIASES = {
    "agent_checkpoints", "persons", "mpi_match_candidates", "role_assignments", "staff_memberships",
    "tenant_settings", "tenant_texts", "kb_documents", "kb_document_versions", "fee_items", "voice_calls",
    "connector_runs", "consent_events", "outbox", "patient_identifiers", "integration_dead_letters",
    "prescription_items",
}
ALLOWED_ALIAS_CONTEXT = {"integration_dead_letters.purge"}  # LLD 8.5 job name, not a table

# Old names replaced by RENAMES.md (data and backend gap fills); details must use the new names.
RENAMED = {
    "his_ref", "his_uhid", "released_at", "department_payment_rules", "ai_price_versions",
    "FAMILY_LIMIT_REACHED", "ENTITLEMENT_LIMIT_REACHED", "ENTITLEMENT_REQUIRED", "REAUTH_REQUIRED",
    "UPSTREAM_UNAVAILABLE", "LOCAL_LOGIN_ENABLED",
}
# A renamed token may appear only where a task explains the mapping from the criterion's wording.
RENAMED_ALLOWED = {("health_services", "E06-S07")}
RENAMED |= {"health_services"}

OTHER_PARTS = [TRACKER / f"tasks-{p}.json" for p in ("t1", "t2", "t4", "t5", "t6")]
BASELINE_IDS = HERE / "ids-baseline.txt"

ID_RE = re.compile(r"^(?P<story>(E\d{2}|P\d)-S\d{2})-T(?P<n>\d{2})$")
STORY_RE = re.compile(r"^(E\d{2}|P\d)-S\d{2}$")


def load_backlog():
    stories = {}
    for path in BACKLOG:
        data = json.loads(path.read_text(encoding="utf-8"))
        for epic in data["epics"]:
            for s in epic["stories"]:
                stories[s["id"]] = {
                    "epic": epic["id"],
                    "release": s["release"],
                    "layers": s["layers"],
                    "acs": [f"{s['id']}-AC{i}" for i in range(1, len(s["acceptance"]) + 1)],
                }
    return stories


def main() -> int:
    errors: list[str] = []
    try:
        data = json.loads(TASKS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"FAIL: cannot read {TASKS}: {exc}")
        return 1

    if set(data) != {"part", "tasks"} or data.get("part") != "t3":
        errors.append("top level must be {'part': 't3', 'tasks': [...]}")
    tasks = data.get("tasks", [])
    backlog = load_backlog()
    scope = {sid for sid, s in backlog.items() if s["epic"] in SCOPE_EPICS}

    by_id = {}
    per_story = defaultdict(list)
    for t in tasks:
        tid = t.get("id", "?")
        if set(t) != KEYS:
            errors.append(f"{tid}: keys {sorted(set(t) ^ KEYS)} differ from SCHEMA.md")
            continue
        m = ID_RE.match(tid)
        if not m or m["story"] != t["story"]:
            errors.append(f"{tid}: id does not match story {t['story']}")
        if tid in by_id:
            errors.append(f"{tid}: duplicate id")
        by_id[tid] = t
        per_story[t["story"]].append(t)
        if t["story"] not in scope:
            errors.append(f"{tid}: story {t['story']} is outside E04, E06, E07, E08")
        if t["layer"] not in LAYERS:
            errors.append(f"{tid}: layer {t['layer']} not allowed")
        if t["agent"] not in AGENTS:
            errors.append(f"{tid}: agent {t['agent']} not allowed")
        elif t["layer"] in AGENT_BY_LAYER and t["agent"] not in AGENT_BY_LAYER[t["layer"]]:
            errors.append(f"{tid}: agent {t['agent']} does not fit layer {t['layer']}")
        if t["estimate_h"] not in ESTIMATES or not isinstance(t["estimate_h"], int):
            errors.append(f"{tid}: estimate {t['estimate_h']} not in {ESTIMATES}")
        if not isinstance(t["title"], str) or not t["title"].strip() or len(t["title"]) > 140:
            errors.append(f"{tid}: title missing or longer than 140 characters")
        detail = t["detail"]
        if not isinstance(detail, str) or "Done when:" not in detail:
            errors.append(f"{tid}: detail must end with a 'Done when:' clause")
        for token in re.findall(r"`([^`]+)`", (detail if isinstance(detail, str) else "") + " " + str(t["title"])):
            if token in ALIASES and token not in ALLOWED_ALIAS_CONTEXT:
                errors.append(f"{tid}: uses non-canonical table name `{token}`")
            if token in RENAMED and (token, t["story"]) not in RENAMED_ALLOWED:
                errors.append(f"{tid}: uses a name replaced in RENAMES.md: `{token}`")
        if not isinstance(t["acs"], list) or not t["acs"]:
            errors.append(f"{tid}: acs must be a non-empty list")
        if not isinstance(t["depends_on"], list):
            errors.append(f"{tid}: depends_on must be a list")

    # Sequential numbering per story, in file order.
    for sid, ts in per_story.items():
        nums = [int(ID_RE.match(t["id"])["n"]) for t in ts if ID_RE.match(t["id"])]
        if nums != list(range(1, len(ts) + 1)):
            errors.append(f"{sid}: task ids are not sequential from T01 ({nums})")

    # Story coverage, QA, SEC, DOC, layers and acceptance criteria.
    for sid in sorted(scope):
        ts = per_story.get(sid, [])
        story = backlog[sid]
        if not ts:
            errors.append(f"{sid}: no tasks")
            continue
        layers = Counter(t["layer"] for t in ts)
        if layers["QA"] != 1:
            errors.append(f"{sid}: needs exactly one QA task, has {layers['QA']}")
        for layer in story["layers"]:
            if layers[layer] == 0:
                errors.append(f"{sid}: story lists layer {layer} but no task has it")
        if sid not in SEC_NOT_REQUIRED and layers["SEC"] == 0:
            errors.append(f"{sid}: SEC review required")
        if ("DOC" in story["layers"] or sid not in DOC_NOT_REQUIRED) and layers["DOC"] == 0:
            errors.append(f"{sid}: DOC task required")
        all_acs = set(story["acs"])
        build_acs = set()
        for t in ts:
            for ac in t["acs"]:
                if ac not in all_acs:
                    errors.append(f"{t['id']}: criterion {ac} is not in {sid}")
            if t["layer"] != "QA":
                build_acs.update(t["acs"])
        missing_build = all_acs - build_acs
        if missing_build:
            errors.append(f"{sid}: criteria without a build task: {sorted(missing_build)}")
        qa = [t for t in ts if t["layer"] == "QA"]
        if qa and set(qa[0]["acs"]) != all_acs:
            errors.append(f"{sid}: QA task must automate every criterion, missing {sorted(all_acs - set(qa[0]['acs']))}")

    # Frozen ids: tasks already published must keep their ids (UPDATE-PASS rule 3).
    if BASELINE_IDS.exists():
        for old in BASELINE_IDS.read_text(encoding="utf-8").split():
            if old not in by_id:
                errors.append(f"{old}: a published task id was removed or renumbered")

    # Other parts' tasks, for cross-part task-id dependencies and the whole-graph cycle check.
    others: dict[str, dict] = {}
    for path in OTHER_PARTS:
        if path.exists():
            for x in json.loads(path.read_text(encoding="utf-8"))["tasks"]:
                others[x["id"]] = x
    tasks_by_story = defaultdict(list)
    for x in list(others.values()) + list(by_id.values()):
        tasks_by_story[x["story"]].append(x["id"])

    # Dependencies: resolve, no self, no later release, no cross-part story ids, no cycles.
    story_deps_left = []
    for tid, t in by_id.items():
        rel = RELEASE_ORDER[backlog[t["story"]]["release"]]
        for dep in t["depends_on"]:
            if dep == tid:
                errors.append(f"{tid}: depends on itself")
                continue
            if ID_RE.match(dep):
                if dep in by_id:
                    dep_story = by_id[dep]["story"]
                elif dep in others:
                    dep_story = others[dep]["story"]
                else:
                    errors.append(f"{tid}: depends on unknown task {dep}")
                    continue
            elif STORY_RE.match(dep):
                if dep not in backlog:
                    errors.append(f"{tid}: depends on unknown story {dep}")
                    continue
                if dep in scope:
                    errors.append(f"{tid}: in-scope dependency {dep} must name a task id")
                story_deps_left.append(f"{tid} -> {dep}")
                dep_story = dep
            else:
                errors.append(f"{tid}: dependency {dep} is neither a task id nor a story id")
                continue
            if RELEASE_ORDER[backlog[dep_story]["release"]] > rel:
                errors.append(
                    f"{tid} ({backlog[t['story']]['release']}) depends on {dep} "
                    f"({backlog[dep_story]['release']}), a later release"
                )
    for item in story_deps_left:
        errors.append(f"cross-part story-id dependency left (use exact task ids): {item}")

    # Whole graph across all parts (a story id expands to every task of that story, as render_tracker does).
    graph = defaultdict(list)
    for x in list(others.values()) + list(by_id.values()):
        for dep in x["depends_on"]:
            if ID_RE.match(dep):
                graph[x["id"]].append(dep)
            elif STORY_RE.match(dep):
                graph[x["id"]].extend(tasks_by_story.get(dep, []))
    ours = set(by_id)
    state: dict[str, int] = {}
    stack: list[str] = []
    seen_cycles = set()

    def visit(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for nxt in graph.get(node, []):
            if state.get(nxt) == 1:
                cyc = stack[stack.index(nxt):] + [nxt]
                if ours & set(cyc):
                    key = frozenset(cyc)
                    if key not in seen_cycles:
                        seen_cycles.add(key)
                        errors.append("cycle with a t3 task: " + " -> ".join(cyc))
            elif state.get(nxt) is None and (nxt in by_id or nxt in others):
                visit(nxt)
        stack.pop()
        state[node] = 2

    sys.setrecursionlimit(20000)
    for node in list(by_id) + list(others):
        if state.get(node) is None:
            visit(node)

    # Summary.
    hours_layer = Counter()
    hours_agent = Counter()
    hours_release = Counter()
    count_layer = Counter()
    count_agent = Counter()
    count_release = Counter()
    for t in tasks:
        if set(t) != KEYS:
            continue
        rel = backlog.get(t["story"], {}).get("release", "?")
        hours_layer[t["layer"]] += t["estimate_h"]
        hours_agent[t["agent"]] += t["estimate_h"]
        hours_release[rel] += t["estimate_h"]
        count_layer[t["layer"]] += 1
        count_agent[t["agent"]] += 1
        count_release[rel] += 1
    total_h = sum(hours_layer.values())
    print(f"tasks: {len(tasks)}  stories: {len(per_story)}/{len(scope)}  hours: {total_h}")
    print("by layer:   " + ", ".join(f"{k} {count_layer[k]} ({hours_layer[k]} h)" for k in LAYERS if count_layer[k]))
    print("by release: " + ", ".join(f"{k} {count_release[k]} ({hours_release[k]} h)" for k in sorted(count_release)))
    print("by agent:")
    for agent, h in hours_agent.most_common():
        print(f"  {agent}: {count_agent[agent]} tasks, {h} h")
    by_epic = Counter()
    by_epic_h = Counter()
    for t in tasks:
        by_epic[t["story"][:3]] += 1
        by_epic_h[t["story"][:3]] += t["estimate_h"]
    print("by epic:    " + ", ".join(f"{k} {by_epic[k]} ({by_epic_h[k]} h)" for k in sorted(by_epic)))

    if errors:
        print(f"\nFAIL: {len(errors)} problem(s)")
        for e in errors:
            print("  - " + e)
        return 1
    print("\nOK: tasks-t3.json is valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
