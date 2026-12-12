"""Validate tracker/tasks-t6.json against SCHEMA.md, BRIEF-TASKS.md and UPDATE-PASS.md.

Run: python tracker/src_t6/validate.py
Exit code 0 and "CLEAN" when every check passes.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SP = HERE.parent.parent
TASKS = SP / "tracker" / "tasks-t6.json"
BASELINE = HERE / "baseline_ids.json"
OTHER_PARTS = [SP / "tracker" / f"tasks-t{n}.json" for n in range(1, 6)]
SCOPE = ("E18", "E19", "E20", "E21", "E22")

LAYERS = {"BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC"}
ESTIMATES = {1, 2, 3, 4, 6, 8, 12, 16}
AGENTS = {
    "slotsense-solution-architect",
    "slotsense-product-owner",
    "slotsense-backend-engineer",
    "slotsense-database-engineer",
    "slotsense-ai-engineer",
    "slotsense-integration-engineer",
    "slotsense-frontend-engineer",
    "slotsense-ui-designer",
    "slotsense-security-engineer",
    "slotsense-healthcare-compliance-analyst",
    "slotsense-devops-engineer",
    "slotsense-qa-engineer",
}
ROUTING = {
    "BE": {"slotsense-backend-engineer"},
    "FE": {"slotsense-ui-designer", "slotsense-frontend-engineer"},
    "DB": {"slotsense-database-engineer"},
    "AI": {"slotsense-ai-engineer"},
    "INT": {"slotsense-integration-engineer"},
    "OPS": {"slotsense-devops-engineer"},
    "SEC": {"slotsense-security-engineer"},
    "QA": {"slotsense-qa-engineer"},
    "DOC": AGENTS,
}
KEYS = {"id", "story", "layer", "title", "detail", "agent", "estimate_h", "depends_on", "acs"}
RELEASE_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3}

SEC_REQUIRED = {
    "E18-S01", "E18-S02", "E18-S03", "E18-S04", "E18-S06", "E18-S07", "E18-S08", "E18-S10",
    "E19-S01", "E19-S02", "E19-S03", "E19-S04", "E19-S05", "E19-S06", "E19-S07", "E19-S08",
    "E19-S09", "E19-S10",
    "E20-S02", "E20-S03", "E20-S04", "E20-S05", "E20-S06", "E20-S08", "E20-S10",
    "E21-S01", "E21-S02", "E21-S03", "E21-S06", "E21-S07", "E21-S09", "E21-S11",
    "E22-S01", "E22-S05", "E22-S06", "E22-S09", "E22-S11",
}
DOC_REQUIRED = {
    "E18-S02", "E18-S07", "E18-S08", "E18-S09",
    "E19-S01", "E19-S02", "E19-S03", "E19-S08", "E19-S09", "E19-S10",
    "E20-S01", "E20-S03", "E20-S09",
    "E21-S06", "E21-S09", "E21-S10",
    "E22-S01", "E22-S10", "E22-S11",
}
# Alias table names (data LLD 3.18) and names retired by RENAMES.md or the PO pass.
RETIRED = {
    "persons", "tenant_settings", "kb_documents", "kb_document_versions", "fee_items",
    "consent_events", "outbox", "patient_identifiers", "role_assignments", "tenant_texts",
    "voice_calls", "prescription_items", "connector_runs", "integration_dead_letters",
    "agent_checkpoints", "staff_memberships", "mpi_match_candidates",
    "department_payment_rules", "ai_price_versions", "removed_at", "removed_reason",
    "removed_by", "whatsapp.utility.survey", "ai.document_read", "ai.staff_answer",
    "documents.storage_mb", "ENTITLEMENT_REQUIRED", "webhook.signature_invalid",
    "health_services",
}
RETIRED_TEXT = (
    "ENTITLEMENT_REQUIRED",
    "UPSTREAM_UNAVAILABLE",
    "REAUTH_REQUIRED",
    "/api/v1/reports/pre7",
    "(staff)/reports/pre7",
    "/api/patient/v1/uploads/current`",
    "apps/patient/app/complaints",
    "apps/patient/app/doctors",
    "apps/patient/app/upload/",
)
MARKETING = ("seamless", "robust", "world-class", "cutting-edge", "leverage", "best-in-class")


def load_backlog() -> dict[str, dict]:
    stories: dict[str, dict] = {}
    for part in ("a", "b", "c"):
        data = json.loads((SP / "backlog" / f"part-{part}.json").read_text(encoding="utf-8"))
        for epic in data["epics"]:
            for s in epic["stories"]:
                stories[s["id"]] = s
    return stories


def main() -> int:
    errors: list[str] = []
    warn: list[str] = []
    try:
        doc = json.loads(TASKS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"FAIL: cannot parse {TASKS}: {exc}")
        return 1

    stories = load_backlog()
    other: dict[str, dict] = {}
    for path in OTHER_PARTS:
        for t in json.loads(path.read_text(encoding="utf-8"))["tasks"]:
            other[t["id"]] = t
    tasks_by_story: dict[str, list[str]] = defaultdict(list)
    for t in other.values():
        tasks_by_story[t["story"]].append(t["id"])

    if set(doc) != {"part", "tasks"} or doc.get("part") != "t6":
        errors.append("top level must be exactly {part: 't6', tasks: [...]}")
    tasks = doc.get("tasks", [])
    by_id: dict[str, dict] = {}
    per_story: dict[str, list[dict]] = defaultdict(list)

    for t in tasks:
        tid = t.get("id", "?")
        if set(t) != KEYS:
            errors.append(f"{tid}: keys {sorted(set(t) ^ KEYS)} differ from SCHEMA.md")
            continue
        if tid in by_id:
            errors.append(f"{tid}: duplicate id")
        by_id[tid] = t
        m = re.fullmatch(r"((E1[89]|E2[0-2])-S\d{2})-T(\d{2})", tid)
        if not m or m.group(1) != t["story"]:
            errors.append(f"{tid}: id must be <story>-Tnn and match story {t['story']}")
        if t["story"] not in stories:
            errors.append(f"{tid}: story {t['story']} not in backlog")
        per_story[t["story"]].append(t)
        if t["layer"] not in LAYERS:
            errors.append(f"{tid}: layer {t['layer']}")
        if t["agent"] not in AGENTS:
            errors.append(f"{tid}: agent {t['agent']}")
        elif t["agent"] not in ROUTING.get(t["layer"], set()):
            errors.append(f"{tid}: agent {t['agent']} does not own layer {t['layer']}")
        if t["estimate_h"] not in ESTIMATES or not isinstance(t["estimate_h"], int):
            errors.append(f"{tid}: estimate {t['estimate_h']}")
        if not isinstance(t["title"], str) or len(t["title"]) < 15:
            errors.append(f"{tid}: title too short")
        det = t["detail"]
        if not isinstance(det, str) or "Done when:" not in det:
            errors.append(f"{tid}: detail must end with 'Done when: ...'")
        elif det.rfind("Done when:") < len(det) * 0.4:
            errors.append(f"{tid}: 'Done when:' should close the detail")
        low = (t["title"] + " " + det).lower()
        for w in MARKETING:
            if w in low:
                errors.append(f"{tid}: marketing word '{w}'")
        for name in re.findall(r"`([A-Za-z_][A-Za-z0-9_.]*)`", t["title"] + " " + det):
            if name in RETIRED:
                errors.append(f"{tid}: retired or alias name `{name}`; use the canonical name")
        for old in RETIRED_TEXT:
            if old in det:
                errors.append(f"{tid}: retired text '{old}' (RENAMES.md or UPDATE-PASS.md)")
        if not isinstance(t["depends_on"], list) or not isinstance(t["acs"], list):
            errors.append(f"{tid}: depends_on and acs must be lists")
        for ac in t["acs"]:
            if not re.fullmatch(re.escape(t["story"]) + r"-AC\d+", ac):
                errors.append(f"{tid}: acceptance id {ac} not of its own story")
        if t["layer"] == "QA" and t["agent"] != "slotsense-qa-engineer":
            errors.append(f"{tid}: QA task must be owned by slotsense-qa-engineer")

    # Never renumber or delete (UPDATE-PASS.md section 3)
    if BASELINE.exists():
        base = json.loads(BASELINE.read_text(encoding="utf-8"))
        for bid, info in base.items():
            cur = by_id.get(bid)
            if cur is None:
                errors.append(f"{bid}: existing task id deleted")
            elif cur["story"] != info["story"] or cur["layer"] != info["layer"]:
                errors.append(f"{bid}: existing task changed story or layer (renumbered?)")
        added = sorted(set(by_id) - set(base))
    else:
        added = []
        warn.append("no baseline_ids.json; renumbering not checked")

    # Story coverage
    scope_stories = [sid for sid in stories if sid.split("-")[0] in SCOPE]
    for sid in scope_stories:
        st = stories[sid]
        ts = per_story.get(sid, [])
        if not ts:
            errors.append(f"{sid}: no tasks")
            continue
        nums = [int(t["id"][-2:]) for t in ts]
        if nums != list(range(1, len(ts) + 1)):
            errors.append(f"{sid}: task numbers not sequential from T01: {nums}")
        qa = [t for t in ts if t["layer"] == "QA"]
        if len(qa) != 1:
            errors.append(f"{sid}: {len(qa)} QA tasks (exactly one required)")
        if sid in SEC_REQUIRED and not any(t["layer"] == "SEC" for t in ts):
            errors.append(f"{sid}: SEC task required")
        if sid in DOC_REQUIRED and not any(t["layer"] == "DOC" for t in ts):
            errors.append(f"{sid}: DOC task required")
        for layer in st["layers"]:
            if layer != "QA" and not any(t["layer"] == layer for t in ts):
                errors.append(f"{sid}: listed layer {layer} has no task")
        all_acs = {f"{sid}-AC{i}" for i in range(1, len(st["acceptance"]) + 1)}
        build_acs = {a for t in ts if t["layer"] != "QA" for a in t["acs"]}
        qa_acs = {a for t in qa for a in t["acs"]}
        for ac in sorted(all_acs - build_acs):
            errors.append(f"{sid}: {ac} not covered by a build task")
        for ac in sorted(all_acs - qa_acs):
            errors.append(f"{sid}: {ac} not covered by the QA task")
        for ac in sorted((build_acs | qa_acs) - all_acs):
            errors.append(f"{sid}: {ac} does not exist")
        if not 3 <= len(ts) <= 9:
            warn.append(f"{sid}: {len(ts)} tasks")
    for sid in per_story:
        if sid not in scope_stories:
            errors.append(f"{sid}: outside scope E18-E22")

    # Dependencies: exact task ids only, release order, cycles across all six parts
    def rel(sid: str) -> int:
        return RELEASE_ORDER[stories[sid]["release"]]

    narrowed_ext = 0
    for tid, t in by_id.items():
        for d in t["depends_on"]:
            if d == tid:
                errors.append(f"{tid}: depends on itself")
            elif d in by_id:
                if rel(by_id[d]["story"]) > rel(t["story"]):
                    errors.append(f"{tid}: depends on later-release task {d}")
            elif d in other:
                narrowed_ext += 1
                if rel(other[d]["story"]) > rel(t["story"]):
                    errors.append(f"{tid}: depends on later-release task {d}")
            elif d in stories:
                errors.append(f"{tid}: story-id dependency {d}; name the exact task ids")
            else:
                errors.append(f"{tid}: unresolved dependency {d}")

    graph: dict[str, list[str]] = {}
    for src in list(other.values()) + list(by_id.values()):
        edges: list[str] = []
        for d in src["depends_on"]:
            if d in other or d in by_id:
                edges.append(d)
            elif d in stories:
                edges.extend(tasks_by_story.get(d, []))
                edges.extend(x["id"] for x in per_story.get(d, []))
        graph[src["id"]] = edges
    state: dict[str, int] = {}
    cycles: set[str] = set()

    def visit(n: str, path: list[str]) -> None:
        state[n] = 1
        path.append(n)
        for m in graph.get(n, []):
            if state.get(m) == 1:
                cyc = path[path.index(m):] + [m]
                if any(x in by_id for x in cyc):
                    cycles.add(" -> ".join(cyc))
            elif m not in state:
                visit(m, path)
        path.pop()
        state[n] = 2

    sys.setrecursionlimit(20000)
    for n in graph:
        if n not in state:
            visit(n, [])
    for c in sorted(cycles):
        errors.append("cycle through t6: " + c)

    # Summaries for the report
    hours_layer: Counter[str] = Counter()
    hours_agent: Counter[str] = Counter()
    hours_rel: Counter[str] = Counter()
    count_layer: Counter[str] = Counter()
    count_agent: Counter[str] = Counter()
    count_rel: Counter[str] = Counter()
    for t in tasks:
        r = stories[t["story"]]["release"] if t.get("story") in stories else "?"
        hours_layer[t["layer"]] += t["estimate_h"]
        count_layer[t["layer"]] += 1
        hours_agent[t["agent"]] += t["estimate_h"]
        count_agent[t["agent"]] += 1
        hours_rel[r] += t["estimate_h"]
        count_rel[r] += 1
    print(f"tasks: {len(tasks)}  hours: {sum(hours_layer.values())}  stories: {len(per_story)}")
    print(f"added since baseline: {', '.join(added) if added else 'none'}")
    print(f"dependencies on exact tasks of other parts: {narrowed_ext}")
    for title, hc, cc in (
        ("layer", hours_layer, count_layer),
        ("agent", hours_agent, count_agent),
        ("release", hours_rel, count_rel),
    ):
        print(f"by {title}:")
        for k in sorted(hc):
            print(f"  {k:42s} {cc[k]:4d} tasks {hc[k]:5d} h")
    for w in warn:
        print("note:", w)
    if errors:
        print(f"FAIL: {len(errors)} problem(s)")
        for e in errors:
            print("  -", e)
        return 1
    print("CLEAN")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
