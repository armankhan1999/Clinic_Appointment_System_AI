"""Build and validate part-b.json (epics E03, E04, E06-E12) for the SlotSense AI Phase 2 backlog.

Usage: python -I build_b.py <backlog_dir>
"""

import importlib
import json
import re
import sys
from pathlib import Path

HERE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from b_common import PERSONAS  # noqa: E402

MODULES = ["b_e03", "b_e04", "b_e06", "b_e07", "b_e08", "b_e09", "b_e10", "b_e11", "b_e12"]
EXPECTED_EPICS = ["E03", "E04", "E06", "E07", "E08", "E09", "E10", "E11", "E12"]
EPIC_KEYS = [
    "id", "feature", "title", "group", "goal", "pain", "in_scope", "out_of_scope", "plans", "metered",
    "tenant_settings", "release", "priority", "depends_on", "compliance", "nfrs", "success_metrics", "risks", "stories",
]
STORY_KEYS = [
    "id", "title", "as_a", "i_want", "so_that", "priority", "release", "points", "layers", "depends_on",
    "plan_gate", "acceptance",
]
POINTS = {1, 2, 3, 5, 8, 13}
LAYERS = {"BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC"}
PRIORITIES = {"Must", "Should", "Could"}
RELEASES = {"R0", "R1", "R2", "R3"}
PLAN_GATES = {"All plans", "Hospital and Hospital chain", "Hospital chain"}
GROUPS = {"SaaS platform foundations", "Patient identity", "Access and front office"}
STORY_RE = re.compile(r"^E(03|04|06|07|08|09|10|11|12)-S\d{2}$")
EPIC_DEP_RE = re.compile(r"^(P[1-8]|E(0[1-9]|1\d|2[0-2]))$")
RELEASE_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3}

# Stories that carry each epic's "each hospital sets" configuration and, where metered, its metering.
CONFIG_STORY = {
    "E03": "E03-S10", "E04": "E04-S12", "E06": "E06-S10", "E07": "E07-S10", "E08": "E08-S01",
    "E09": "E09-S08", "E10": "E10-S12", "E11": "E11-S11", "E12": "E12-S12",
}
METER_STORY = {"E03": "E03-S09", "E04": "E04-S11", "E08": "E08-S10", "E10": "E10-S11", "E11": "E11-S09", "E12": "E12-S11"}
EVAL_STORY = {"E07": "E07-S09", "E09": "E09-S07", "E10": "E10-S10", "E11": "E11-S10", "E12": "E12-S10"}


def build():
    epics = []
    for name in MODULES:
        mod = importlib.import_module(name)
        epics.append(mod.EPIC)
    return {"part": "b", "personas": [], "nfrs": [], "epics": epics}


def validate(doc):
    errors = []
    ids = set()
    story_ids = {}
    if doc.get("part") != "b" or doc.get("personas") != [] or doc.get("nfrs") != []:
        errors.append("top level: part must be 'b' and personas/nfrs empty arrays")
    if [e["id"] for e in doc["epics"]] != EXPECTED_EPICS:
        errors.append(f"epic ids/order: {[e['id'] for e in doc['epics']]}")
    for e in doc["epics"]:
        eid = e["id"]
        missing = [k for k in EPIC_KEYS if k not in e]
        if missing:
            errors.append(f"{eid}: missing keys {missing}")
        if eid in ids:
            errors.append(f"duplicate id {eid}")
        ids.add(eid)
        if e["feature"] != "F" + str(int(eid[1:])):
            errors.append(f"{eid}: feature {e['feature']} does not match")
        if e["group"] not in GROUPS:
            errors.append(f"{eid}: group {e['group']}")
        if e["priority"] not in PRIORITIES or e["release"] not in RELEASES:
            errors.append(f"{eid}: priority/release")
        for d in e["depends_on"]:
            if not EPIC_DEP_RE.match(d) or d == eid:
                errors.append(f"{eid}: bad epic dependency {d}")
        for k in ["in_scope", "out_of_scope", "compliance", "success_metrics", "risks"]:
            if not e[k]:
                errors.append(f"{eid}: empty {k}")
        n = len(e["stories"])
        if not 4 <= n <= 12:
            errors.append(f"{eid}: {n} stories (need 4-12)")
        for i, s in enumerate(e["stories"], start=1):
            sid = s.get("id", "?")
            missing = [k for k in STORY_KEYS if k not in s]
            if missing:
                errors.append(f"{sid}: missing keys {missing}")
                continue
            if not STORY_RE.match(sid) or not sid.startswith(eid + "-"):
                errors.append(f"{sid}: bad id")
            if sid != f"{eid}-S{i:02d}":
                errors.append(f"{sid}: not sequential (expected {eid}-S{i:02d})")
            if sid in ids:
                errors.append(f"duplicate id {sid}")
            ids.add(sid)
            story_ids[sid] = s
            if s["as_a"] not in PERSONAS:
                errors.append(f"{sid}: unknown persona {s['as_a']!r}")
            if s["priority"] not in PRIORITIES:
                errors.append(f"{sid}: priority {s['priority']}")
            if s["release"] not in RELEASES:
                errors.append(f"{sid}: release {s['release']}")
            if s["points"] not in POINTS:
                errors.append(f"{sid}: points {s['points']}")
            if not s["layers"] or not set(s["layers"]) <= LAYERS or len(set(s["layers"])) != len(s["layers"]):
                errors.append(f"{sid}: layers {s['layers']}")
            if s["plan_gate"] not in PLAN_GATES:
                errors.append(f"{sid}: plan_gate {s['plan_gate']}")
            acs = s["acceptance"]
            if not 3 <= len(acs) <= 7:
                errors.append(f"{sid}: {len(acs)} acceptance criteria (need 3-7)")
            for j, a in enumerate(acs, start=1):
                if set(a) != {"given", "when", "then"} or not all(isinstance(a[k], str) and a[k].strip() for k in a):
                    errors.append(f"{sid}-AC{j}: malformed")
            for f in ["title", "i_want", "so_that"]:
                if not s[f].strip():
                    errors.append(f"{sid}: empty {f}")
            if "notes" in s and "not verified" in s["notes"].lower() and "Not verified:" not in s["notes"]:
                errors.append(f"{sid}: notes must use the exact 'Not verified:' prefix")
    for sid, s in story_ids.items():
        for d in s["depends_on"]:
            if d not in story_ids:
                errors.append(f"{sid}: depends on unknown or out-of-part story {d}")
            elif d == sid:
                errors.append(f"{sid}: depends on itself")
            elif RELEASE_ORDER[story_ids[d]["release"]] > RELEASE_ORDER[s["release"]]:
                errors.append(f"{sid} ({s['release']}) depends on later-release {d} ({story_ids[d]['release']})")
    # cycle check
    state = {}

    def visit(n, path):
        if state.get(n) == 1:
            errors.append(f"dependency cycle: {' -> '.join(path + [n])}")
            return
        if state.get(n) == 2:
            return
        state[n] = 1
        for d in story_ids[n]["depends_on"]:
            if d in story_ids:
                visit(d, path + [n])
        state[n] = 2

    for n in story_ids:
        visit(n, [])
    for table, label in [(CONFIG_STORY, "config"), (METER_STORY, "metering"), (EVAL_STORY, "eval")]:
        for eid, sid in table.items():
            if sid not in story_ids:
                errors.append(f"{eid}: {label} story {sid} missing")
    return errors


def text_checks(raw):
    problems = []
    for ch in set(raw):
        cp = ord(ch)
        if cp > 0x2FFF and not (0x0900 <= cp <= 0x097F):
            problems.append(f"unexpected character U+{cp:04X}")
    for word in ["TODO", "TBD", "lorem", "by DynPro"]:
        if word.lower() in raw.lower():
            problems.append(f"placeholder text found: {word}")
    return problems


def coverage(doc):
    rows = []
    for e in doc["epics"]:
        st = e["stories"]
        acs = [a for s in st for a in s["acceptance"]]
        joined = [" ".join(a.values()).lower() for a in acs]
        rows.append({
            "epic": e["id"],
            "stories": len(st),
            "points": sum(s["points"] for s in st),
            "criteria": len(acs),
            "isolation": sum("tenant b" in t or "another tenant" in t or "cross-tenant" in t or "crosses tenants" in t for t in joined),
            "audit": sum("audit" in t for t in joined),
            "a11y": sum("4.5:1" in t for t in joined),
            "external_failure": sum(any(w in t for w in ["times out", "timeout", "5xx", "circuit breaker", "does not answer", "unreachable", "fails"]) for t in joined),
            "not_verified": sum("Not verified:" in s.get("notes", "") for s in st)
            + sum("Not verified:" in r for r in e["risks"]),
        })
    return rows


def main():
    doc = build()
    errors = validate(doc)
    out = HERE / "part-b.json"
    raw = json.dumps(doc, ensure_ascii=False, indent=2)
    errors += text_checks(raw)
    out.write_text(raw + "\n", encoding="utf-8")
    reloaded = json.loads(out.read_text(encoding="utf-8"))
    if reloaded != doc:
        errors.append("round-trip mismatch")
    total_s = total_p = total_ac = 0
    print(f"{'epic':5} {'stories':>7} {'points':>6} {'ACs':>4} {'iso':>4} {'audit':>5} {'a11y':>4} {'ext':>4} {'NV':>3}")
    for r in coverage(doc):
        total_s += r["stories"]
        total_p += r["points"]
        total_ac += r["criteria"]
        print(f"{r['epic']:5} {r['stories']:>7} {r['points']:>6} {r['criteria']:>4} {r['isolation']:>4} {r['audit']:>5} {r['a11y']:>4} {r['external_failure']:>4} {r['not_verified']:>3}")
    print(f"TOTAL {total_s:>7} {total_p:>6} {total_ac:>4}")
    print(f"wrote {out} ({out.stat().st_size} bytes)")
    if errors:
        print(f"VALIDATION FAILED: {len(errors)} error(s)")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    print("VALIDATION PASSED")


if __name__ == "__main__":
    main()
