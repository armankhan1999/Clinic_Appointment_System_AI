"""Build and validate backlog part c (E13-E22) as part-c.json in the SCHEMA.md format.

Run from any directory: python build_c.py
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import c1  # noqa: E402
import c2  # noqa: E402
import c3  # noqa: E402
import c4  # noqa: E402
import c5  # noqa: E402
import c_extra  # noqa: E402

PERSONAS = {
    "Patient",
    "Caregiver (account holder booking for family)",
    "Front-desk executive",
    "Registration desk",
    "Call-centre agent",
    "Call-centre supervisor",
    "Doctor",
    "Nurse",
    "Lab and radiology staff",
    "Cashier",
    "Finance manager",
    "TPA desk executive",
    "Quality and NABH coordinator",
    "Data protection officer (DPO)",
    "Branch admin",
    "Chain admin",
    "Chain leadership (COO, CFO)",
    "Hospital IT and integration admin",
    "SlotSense operations (support and billing)",
    "SlotSense implementation engineer",
    "Platform operator (SlotSense engineer with audited break-glass access)",
}
LAYERS = {"BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC"}
PRIORITIES = {"Must", "Should", "Could"}
RELEASES = {"R0", "R1", "R2", "R3"}
POINTS = {1, 2, 3, 5, 8, 13}
EPIC_KEYS = [
    "id", "feature", "title", "group", "goal", "pain", "in_scope", "out_of_scope", "plans", "metered",
    "tenant_settings", "release", "priority", "depends_on", "compliance", "nfrs", "success_metrics", "risks",
    "stories",
]
STORY_KEYS = [
    "id", "title", "as_a", "i_want", "so_that", "priority", "release", "points", "layers", "depends_on",
    "plan_gate", "acceptance", "notes",
]
EPIC_REF = re.compile(r"^(E(0[1-9]|1\d|2[0-2])|P[1-8])$")


def texts(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from texts(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from texts(v)


def validate(doc: dict) -> list[str]:
    errors: list[str] = []
    if doc.get("part") != "c":
        errors.append("part must be 'c'")
    if doc.get("personas") != [] or doc.get("nfrs") != []:
        errors.append("personas and nfrs must be empty arrays in part c")
    expected = [f"E{n}" for n in range(13, 23)]
    epic_ids = [e["id"] for e in doc["epics"]]
    if epic_ids != expected:
        errors.append(f"epic ids {epic_ids} != {expected}")
    all_story_ids: list[str] = []
    for epic in doc["epics"]:
        eid = epic["id"]
        if list(epic.keys()) != EPIC_KEYS:
            errors.append(f"{eid}: keys {list(epic.keys())}")
        if epic["feature"] != "F" + str(int(eid[1:])):
            errors.append(f"{eid}: feature {epic['feature']}")
        for k in EPIC_KEYS:
            if k in ("nfrs", "stories"):
                continue
            if epic[k] in ("", [], None):
                errors.append(f"{eid}: empty {k}")
        if epic["priority"] not in PRIORITIES or epic["release"] not in RELEASES:
            errors.append(f"{eid}: bad priority or release")
        for ref in epic["depends_on"]:
            if not EPIC_REF.match(ref) or ref == eid:
                errors.append(f"{eid}: bad epic dependency {ref}")
        stories = epic["stories"]
        if not 4 <= len(stories) <= 12:
            errors.append(f"{eid}: {len(stories)} stories")
        for i, s in enumerate(stories, start=1):
            sid = s["id"]
            if sid != f"{eid}-S{i:02d}":
                errors.append(f"{sid}: expected {eid}-S{i:02d}")
            if list(s.keys()) != STORY_KEYS:
                errors.append(f"{sid}: keys {list(s.keys())}")
            for k in ("title", "as_a", "i_want", "so_that", "plan_gate"):
                if not s[k].strip():
                    errors.append(f"{sid}: empty {k}")
            if s["as_a"] not in PERSONAS:
                errors.append(f"{sid}: persona {s['as_a']!r} not in brief section 9")
            if s["priority"] not in PRIORITIES:
                errors.append(f"{sid}: priority {s['priority']}")
            if s["release"] not in RELEASES:
                errors.append(f"{sid}: release {s['release']}")
            if s["points"] not in POINTS:
                errors.append(f"{sid}: points {s['points']}")
            if not s["layers"] or not set(s["layers"]) <= LAYERS or len(set(s["layers"])) != len(s["layers"]):
                errors.append(f"{sid}: layers {s['layers']}")
            n_ac = len(s["acceptance"])
            if not 3 <= n_ac <= 7:
                errors.append(f"{sid}: {n_ac} acceptance criteria")
            for j, a in enumerate(s["acceptance"], start=1):
                if list(a.keys()) != ["given", "when", "then"] or not all(v.strip() for v in a.values()):
                    errors.append(f"{sid}-AC{j}: malformed")
            all_story_ids.append(sid)
    if len(all_story_ids) != len(set(all_story_ids)):
        errors.append("duplicate story ids")
    known = set(all_story_ids)
    graph: dict[str, list[str]] = {}
    for epic in doc["epics"]:
        for s in epic["stories"]:
            graph[s["id"]] = s["depends_on"]
            for d in s["depends_on"]:
                if d not in known:
                    errors.append(f"{s['id']}: depends on unknown or other-part story {d}")
                if d == s["id"]:
                    errors.append(f"{s['id']}: depends on itself")
    state: dict[str, int] = {}

    def visit(node: str, path: list[str]) -> None:
        if state.get(node) == 1:
            errors.append("dependency cycle: " + " -> ".join(path + [node]))
            return
        if state.get(node) == 2:
            return
        state[node] = 1
        for nxt in graph.get(node, []):
            visit(nxt, path + [node])
        state[node] = 2

    for node in graph:
        visit(node, [])
    for t in texts(doc):
        if t.count("`") % 2:
            errors.append(f"unbalanced backticks: {t[:80]}")
        if "DynPro" in t or "TODO" in t:
            errors.append(f"forbidden text: {t[:80]}")
        if "<" in t and re.search(r"<[a-zA-Z/]", t):
            errors.append(f"HTML-like text: {t[:80]}")
    return errors


def main() -> int:
    doc = {"part": "c", "personas": [], "nfrs": [], "epics": c1.EPICS + c2.EPICS + c3.EPICS + c4.EPICS + c5.EPICS}
    c_extra.apply(doc)
    out = HERE / "part-c.json"
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    reloaded = json.loads(out.read_text(encoding="utf-8"))
    errors = validate(reloaded)
    total_stories = total_points = total_ac = 0
    for epic in reloaded["epics"]:
        n = len(epic["stories"])
        pts = sum(s["points"] for s in epic["stories"])
        acs = sum(len(s["acceptance"]) for s in epic["stories"])
        by_release: dict[str, int] = {}
        for s in epic["stories"]:
            by_release[s["release"]] = by_release.get(s["release"], 0) + s["points"]
        total_stories += n
        total_points += pts
        total_ac += acs
        print(f"{epic['id']} {epic['title']}: {n} stories, {pts} points, {acs} ACs, points by release {by_release}")
    print(f"TOTAL: {total_stories} stories, {total_points} points, {total_ac} acceptance criteria")
    print(f"Wrote {out} ({out.stat().st_size} bytes)")
    if errors:
        print("VALIDATION FAILED:")
        for e in errors:
            print(" -", e)
        return 1
    print("VALIDATION PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
