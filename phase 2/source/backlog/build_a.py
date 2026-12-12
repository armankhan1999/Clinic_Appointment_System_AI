"""Build and validate backlog part a (platform enablers P1-P8, E01, E02, E05)."""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE / "a_src"))

import e01_e02  # noqa: E402
import e05  # noqa: E402
import p1_p4  # noqa: E402
import p5_p8  # noqa: E402
from people import NFRS, PERSONAS  # noqa: E402

OUT = HERE / "part-a.json"

PERSONA_NAMES = [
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
]
NFR_AREAS = {"PERF", "AVAIL", "SCAL", "SEC", "PRIV", "OBS", "COST", "A11Y", "I18N", "AI"}
LAYERS = {"BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC"}
PRIORITIES = {"Must", "Should", "Could"}
RELEASES = ["R0", "R1", "R2", "R3"]
POINTS = {1, 2, 3, 5, 8, 13}
BANNED = ["world-class", "seamless", "robust", "cutting-edge", "leverage", "by DynPro"]
EPIC_ORDER = ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "E01", "E02", "E05"]
EPIC_FIELDS = [
    "id", "feature", "title", "group", "goal", "pain", "in_scope", "out_of_scope", "plans", "metered",
    "tenant_settings", "release", "priority", "depends_on", "compliance", "nfrs", "success_metrics", "risks",
    "stories",
]
STORY_FIELDS = [
    "id", "title", "as_a", "i_want", "so_that", "priority", "release", "points", "layers", "depends_on",
    "plan_gate", "acceptance", "notes",
]
STORY_RE = re.compile(r"^(P[1-8]|E\d{2})-S(\d{2})$")
NFR_RE = re.compile(r"^NFR-([A-Z0-9]+)-(\d+)$")
EPIC_RE = re.compile(r"^(P[1-8]|E(0[1-9]|1\d|2[0-2]))$")
REF_RE = re.compile(r"\b((?:P[1-8]|E\d{2})-S\d{2})\b")
NFR_REF_RE = re.compile(r"\bNFR-[A-Z0-9]+-\d+\b")


def assemble() -> dict:
    epics = p1_p4.EPICS + p5_p8.EPICS + e01_e02.EPICS + e05.EPICS
    return {"part": "a", "personas": PERSONAS, "nfrs": NFRS, "epics": epics}


def all_text(obj) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [t for v in obj.values() for t in all_text(v)]
    if isinstance(obj, list):
        return [t for v in obj for t in all_text(v)]
    return []


def validate(doc: dict) -> list[str]:
    errors: list[str] = []
    err = errors.append

    if doc["part"] != "a":
        err("part must be 'a'")

    names = [p["name"] for p in doc["personas"]]
    if names != PERSONA_NAMES:
        err(f"persona names differ from brief section 9: {sorted(set(PERSONA_NAMES) ^ set(names))}")
    for p in doc["personas"]:
        for key in ("name", "who", "needs", "channels"):
            if not p.get(key, "").strip():
                err(f"persona {p.get('name')} missing {key}")

    nfr_ids = set()
    for n in doc["nfrs"]:
        m = NFR_RE.match(n["id"])
        if not m or m.group(1) not in NFR_AREAS or m.group(1) != n["area"]:
            err(f"bad NFR id or area: {n['id']} / {n['area']}")
        if n["id"] in nfr_ids:
            err(f"duplicate NFR id {n['id']}")
        nfr_ids.add(n["id"])
        for key in ("requirement", "target", "verify", "source"):
            if not n.get(key, "").strip():
                err(f"{n['id']} missing {key}")
    if not 30 <= len(doc["nfrs"]) <= 45:
        err(f"NFR count {len(doc['nfrs'])} outside 30-45")
    for area in NFR_AREAS:
        if not any(n["area"] == area for n in doc["nfrs"]):
            err(f"no NFR in area {area}")

    epic_ids = [e["id"] for e in doc["epics"]]
    if epic_ids != EPIC_ORDER:
        err(f"epic list {epic_ids} != {EPIC_ORDER}")

    story_release: dict[str, str] = {}
    story_deps: dict[str, list[str]] = {}
    for e in doc["epics"]:
        if list(e.keys()) != EPIC_FIELDS:
            err(f"{e['id']} fields differ from schema")
        if not EPIC_RE.match(e["id"]):
            err(f"bad epic id {e['id']}")
        if e["priority"] not in PRIORITIES or e["release"] not in RELEASES:
            err(f"{e['id']} bad priority or release")
        for d in e["depends_on"]:
            if not EPIC_RE.match(d) or d == e["id"]:
                err(f"{e['id']} bad epic dependency {d}")
        for n in e["nfrs"]:
            if n not in nfr_ids:
                err(f"{e['id']} unknown NFR {n}")
        for key in ("in_scope", "out_of_scope", "compliance", "nfrs", "success_metrics", "risks"):
            if not e[key]:
                err(f"{e['id']} empty {key}")
        if e["id"].startswith("P") and e["feature"] != "None (platform enabler)":
            err(f"{e['id']} feature should be the platform marker")
        if e["id"].startswith("E") and e["feature"] != f"F{int(e['id'][1:])}":
            err(f"{e['id']} feature {e['feature']} does not match")
        stories = e["stories"]
        if not 4 <= len(stories) <= 12:
            err(f"{e['id']} has {len(stories)} stories")
        for i, s in enumerate(stories, start=1):
            if list(s.keys()) != STORY_FIELDS:
                err(f"{s['id']} fields differ from schema")
            m = STORY_RE.match(s["id"])
            if not m or m.group(1) != e["id"] or int(m.group(2)) != i:
                err(f"story id {s['id']} out of sequence in {e['id']}")
            if s["id"] in story_release:
                err(f"duplicate story id {s['id']}")
            story_release[s["id"]] = s["release"]
            story_deps[s["id"]] = s["depends_on"]
            if s["as_a"] not in PERSONA_NAMES:
                err(f"{s['id']} as_a '{s['as_a']}' is not a persona")
            if s["priority"] not in PRIORITIES or s["release"] not in RELEASES:
                err(f"{s['id']} bad priority or release")
            if s["points"] not in POINTS:
                err(f"{s['id']} points {s['points']}")
            if not s["layers"] or set(s["layers"]) - LAYERS or len(set(s["layers"])) != len(s["layers"]):
                err(f"{s['id']} bad layers {s['layers']}")
            if not 3 <= len(s["acceptance"]) <= 7:
                err(f"{s['id']} has {len(s['acceptance'])} criteria")
            for j, a in enumerate(s["acceptance"], start=1):
                if list(a.keys()) != ["given", "when", "then"] or not all(v.strip() for v in a.values()):
                    err(f"{s['id']}-AC{j} empty or malformed")
            for key in ("title", "i_want", "so_that", "plan_gate"):
                if not s[key].strip():
                    err(f"{s['id']} empty {key}")

    for sid, deps in story_deps.items():
        for d in deps:
            if d not in story_release:
                err(f"{sid} depends on {d}, which is not in part a")
            elif RELEASES.index(story_release[d]) > RELEASES.index(story_release[sid]):
                err(f"{sid} ({story_release[sid]}) depends on later story {d} ({story_release[d]})")

    state: dict[str, int] = {}

    def visit(node: str, path: list[str]) -> None:
        if state.get(node) == 2:
            return
        if state.get(node) == 1:
            err(f"dependency cycle: {' -> '.join(path + [node])}")
            return
        state[node] = 1
        for d in story_deps.get(node, []):
            visit(d, path + [node])
        state[node] = 2

    for sid in story_deps:
        visit(sid, [])

    part_epics = set(EPIC_ORDER)
    for text in all_text(doc["epics"]):
        for ref in REF_RE.findall(text):
            if ref.split("-")[0] in part_epics and ref not in story_release:
                err(f"text refers to missing story {ref}")
        for ref in NFR_REF_RE.findall(text):
            if ref not in nfr_ids:
                err(f"text refers to missing NFR {ref}")
    for text in all_text(doc):
        low = text.lower()
        for word in BANNED:
            if word.lower() in low:
                err(f"banned phrase '{word}' in: {text[:80]}")
        if "<" in text and re.search(r"<[a-zA-Z/][^>]*>", text) and "`" not in text:
            err(f"possible HTML outside code in: {text[:80]}")
    return errors


def summary(doc: dict) -> None:
    total_s = total_p = 0
    for e in doc["epics"]:
        pts = sum(s["points"] for s in e["stories"])
        rel = {}
        for s in e["stories"]:
            rel[s["release"]] = rel.get(s["release"], 0) + 1
        total_s += len(e["stories"])
        total_p += pts
        rels = ", ".join(f"{r}:{rel[r]}" for r in RELEASES if r in rel)
        print(f"{e['id']:4} {len(e['stories']):2} stories {pts:3} pts  [{rels}]  {e['title']}")
    criteria = sum(len(s["acceptance"]) for e in doc["epics"] for s in e["stories"])
    print(f"TOTAL {total_s} stories, {total_p} points, {criteria} criteria, {len(doc['nfrs'])} NFRs, {len(doc['personas'])} personas")


def main() -> int:
    doc = assemble()
    errors = validate(doc)
    if errors:
        for e in errors:
            print("ERROR:", e)
        print(f"{len(errors)} errors; part-a.json not written")
        return 1
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with OUT.open(encoding="utf-8") as fh:
        reloaded = json.load(fh)
    if reloaded != doc:
        print("ERROR: round trip mismatch")
        return 1
    summary(reloaded)
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
