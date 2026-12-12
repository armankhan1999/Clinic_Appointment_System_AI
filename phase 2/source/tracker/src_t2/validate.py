"""Validate tracker/tasks-t2.json against SCHEMA.md and BRIEF-TASKS.md rules."""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

SP = Path(__file__).resolve().parents[2]
FILE = SP / "tracker" / "tasks-t2.json"
REQ = Path(__file__).resolve().parent / "story_requirements.json"
SCOPE_EPICS = ("E01", "E02", "E05", "E03")
FIELDS = ["id", "story", "layer", "title", "detail", "agent", "estimate_h", "depends_on", "acs"]
LAYERS = {"BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC"}
BUILD_LAYERS = {"BE", "FE", "DB", "AI", "INT", "OPS"}
HOURS = {1, 2, 3, 4, 6, 8, 12, 16}
AGENTS = {
    "slotsense-solution-architect", "slotsense-product-owner", "slotsense-backend-engineer",
    "slotsense-database-engineer", "slotsense-ai-engineer", "slotsense-integration-engineer",
    "slotsense-frontend-engineer", "slotsense-ui-designer", "slotsense-security-engineer",
    "slotsense-healthcare-compliance-analyst", "slotsense-devops-engineer", "slotsense-qa-engineer",
}
ROUTING = {
    "DB": {"slotsense-database-engineer"},
    "BE": {"slotsense-backend-engineer"},
    "FE": {"slotsense-frontend-engineer", "slotsense-ui-designer"},
    "AI": {"slotsense-ai-engineer"},
    "INT": {"slotsense-integration-engineer"},
    "OPS": {"slotsense-devops-engineer"},
    "SEC": {"slotsense-security-engineer"},
    "QA": {"slotsense-qa-engineer"},
    "DOC": {"slotsense-backend-engineer", "slotsense-devops-engineer", "slotsense-healthcare-compliance-analyst",
            "slotsense-solution-architect", "slotsense-product-owner"},
}
RELEASE = {"R0": 0, "R1": 1, "R2": 2, "R3": 3}
BANNED = ("world-class", "seamless", "robust", "cutting-edge", "leverage", "best-in-class", "state-of-the-art")

errors: list[str] = []
warnings: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)


def load_backlog() -> dict[str, dict]:
    out = {}
    for name in ("part-a.json", "part-b.json", "part-c.json"):
        data = json.loads((SP / "backlog" / name).read_text(encoding="utf-8"))
        for e in data["epics"]:
            for s in e["stories"]:
                out[s["id"]] = {"epic": e["id"], "release": s["release"], "layers": set(s["layers"]),
                                "n": len(s["acceptance"]), "deps": list(s["depends_on"])}
    return out


def main() -> int:
    backlog = load_backlog()
    notes = json.loads((SP / "lld" / "data" / "notes-a.json").read_text(encoding="utf-8"))
    aliases = set(notes["aliases"])
    controls = {c["id"] for c in json.loads((SP / "security" / "controls.json").read_text(encoding="utf-8"))}
    req = json.loads(REQ.read_text(encoding="utf-8"))
    scope = [sid for sid, s in backlog.items() if s["epic"] in SCOPE_EPICS]

    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"FAIL: JSON does not parse: {exc}")
        return 1
    if list(data) != ["part", "tasks"] or data["part"] != "t2" or not isinstance(data["tasks"], list):
        err("top level must be {'part': 't2', 'tasks': [...]}")
    tasks = data.get("tasks", [])

    ids: dict[str, dict] = {}
    per_story: dict[str, list[dict]] = defaultdict(list)
    for t in tasks:
        if list(t) != FIELDS:
            err(f"{t.get('id')}: fields {list(t)} != {FIELDS}")
            continue
        tid = t["id"]
        if tid in ids:
            err(f"{tid}: duplicate id")
        ids[tid] = t
        if not re.fullmatch(r"(E0[1235]-S\d\d)-T(\d\d)", tid) or not tid.startswith(t["story"] + "-T"):
            err(f"{tid}: id must be <story>-Tnn")
        if t["story"] not in scope:
            err(f"{tid}: story {t['story']} not in scope")
        per_story[t["story"]].append(t)
        if t["layer"] not in LAYERS:
            err(f"{tid}: layer {t['layer']}")
        if t["agent"] not in AGENTS:
            err(f"{tid}: agent {t['agent']}")
        elif t["agent"] not in ROUTING.get(t["layer"], set()):
            err(f"{tid}: agent {t['agent']} not routed for layer {t['layer']}")
        if not isinstance(t["estimate_h"], int) or t["estimate_h"] not in HOURS:
            err(f"{tid}: estimate {t['estimate_h']}")
        for k in ("title", "detail"):
            if not isinstance(t[k], str) or not t[k].strip():
                err(f"{tid}: empty {k}")
        if len(t["title"]) > 150:
            err(f"{tid}: title longer than 150 characters")
        if "Done when:" not in t["detail"] or not t["detail"].rstrip().endswith("."):
            err(f"{tid}: detail must end with a 'Done when: ...' sentence")
        elif t["detail"].rfind("Done when:") < len(t["detail"]) * 0.4:
            err(f"{tid}: 'Done when:' should close the detail")
        low = (t["title"] + " " + t["detail"]).lower()
        for w in BANNED:
            if w in low:
                err(f"{tid}: marketing word {w!r}")
        for tok in re.findall(r"`([a-z_][a-z0-9_.]*)`", t["detail"]):
            if tok.split(".")[-1] in aliases:
                err(f"{tid}: alias table name `{tok}`")
        for ctl in re.findall(r"CTL-\d+", t["detail"]):
            if ctl not in controls:
                err(f"{tid}: unknown control {ctl}")
        if t["layer"] == "SEC" and not re.search(r"CTL-\d\d", t["detail"]):
            err(f"{tid}: SEC task names no control")
        if not isinstance(t["acs"], list) or not isinstance(t["depends_on"], list):
            err(f"{tid}: acs and depends_on must be lists")
            continue
        n = backlog.get(t["story"], {}).get("n", 0)
        for a in t["acs"]:
            m = re.fullmatch(re.escape(t["story"]) + r"-AC(\d+)", a)
            if not m or not 1 <= int(m.group(1)) <= n:
                err(f"{tid}: bad AC {a}")
        if t["layer"] != "QA" and not t["acs"]:
            err(f"{tid}: no acceptance criteria listed")
        if len(set(t["acs"])) != len(t["acs"]) or len(set(t["depends_on"])) != len(t["depends_on"]):
            err(f"{tid}: duplicate entries in acs or depends_on")

    # per-story rules
    for sid in scope:
        st = per_story.get(sid, [])
        if not st:
            err(f"{sid}: no tasks")
            continue
        for i, t in enumerate(st, 1):
            if t["id"] != f"{sid}-T{i:02d}":
                err(f"{sid}: ids not sequential at {t['id']} (expected T{i:02d})")
        layers = {t["layer"] for t in st}
        for lay in backlog[sid]["layers"]:
            if lay not in layers:
                err(f"{sid}: listed layer {lay} has no task")
        qa = [t for t in st if t["layer"] == "QA"]
        if len(qa) != 1:
            err(f"{sid}: {len(qa)} QA tasks (need exactly 1)")
        if qa and st[-1] is not qa[0]:
            err(f"{sid}: QA task should be last in build order")
        r = req.get(sid, {})
        if (r.get("sec") or "SEC" in backlog[sid]["layers"]) and "SEC" not in layers:
            err(f"{sid}: SEC task required")
        if (r.get("doc") or "DOC" in backlog[sid]["layers"]) and "DOC" not in layers:
            err(f"{sid}: DOC task required")
        all_acs = {f"{sid}-AC{k}" for k in range(1, backlog[sid]["n"] + 1)}
        built = {a for t in st if t["layer"] in BUILD_LAYERS for a in t["acs"]}
        for a in sorted(all_acs - built, key=lambda x: int(x.split("AC")[1])):
            err(f"{sid}: {a} not covered by a build task")
        if qa and set(qa[0]["acs"]) != all_acs:
            err(f"{sid}: QA task must list every criterion")
        if len(st) < 3 or len(st) > 14:
            err(f"{sid}: {len(st)} tasks is outside 3-14")

    # dependencies, releases, cycles (update pass: other parts are referenced by exact task id only)
    others: dict[str, dict] = {}
    for f in sorted((SP / "tracker").glob("tasks-t*.json")):
        if f.name == FILE.name:
            continue
        for ot in json.loads(f.read_text(encoding="utf-8"))["tasks"]:
            others[ot["id"]] = ot
    for tid, t in ids.items():
        rel = RELEASE[backlog[t["story"]]["release"]]
        for d in t["depends_on"]:
            if d == tid:
                err(f"{tid}: depends on itself")
            elif d in ids or d in others:
                dst = (ids.get(d) or others[d])["story"]
                if RELEASE[backlog[dst]["release"]] > rel:
                    err(f"{tid}: depends on {d} in a later release")
            elif re.fullmatch(r"(E\d\d|P\d)-S\d\d", d):
                err(f"{tid}: story-id dependency {d}; use the exact task ids")
            else:
                err(f"{tid}: unresolved dependency {d}")

    every = {**others, **ids}
    by_story: dict[str, list[str]] = defaultdict(list)
    for x in every.values():
        by_story[x["story"]].append(x["id"])

    def edges(expand: bool) -> dict[str, list[str]]:
        g: dict[str, list[str]] = defaultdict(list)
        for x in every.values():
            for d in x["depends_on"]:
                if d in every:
                    g[x["id"]].append(d)
                elif expand and d in by_story:
                    g[x["id"]].extend(by_story[d])
        return g

    def sccs(g: dict[str, list[str]]) -> list[list[str]]:
        index, low, on, stack, out, counter = {}, {}, set(), [], [], [0]

        def strong(v: str) -> None:
            work = [(v, iter(g.get(v, [])))]
            index[v] = low[v] = counter[0]; counter[0] += 1; stack.append(v); on.add(v)
            while work:
                node, it = work[-1]
                for w in it:
                    if w not in index:
                        index[w] = low[w] = counter[0]; counter[0] += 1; stack.append(w); on.add(w)
                        work.append((w, iter(g.get(w, []))))
                        break
                    if w in on:
                        low[node] = min(low[node], index[w])
                else:
                    work.pop()
                    if work:
                        low[work[-1][0]] = min(low[work[-1][0]], low[node])
                    if low[node] == index[node]:
                        comp = []
                        while True:
                            w = stack.pop(); on.discard(w); comp.append(w)
                            if w == node:
                                break
                        if len(comp) > 1:
                            out.append(comp)

        for v in list(every):
            if v not in index:
                strong(v)
        return out

    for comp in sccs(edges(False)):
        mine_in = sorted(c for c in comp if c in ids)
        if mine_in:
            err(f"task-level cycle through {', '.join(mine_in)} (with {len(comp) - len(mine_in)} tasks of other parts)")
    for comp in sccs(edges(True)):
        mine_in = sorted(c for c in comp if c in ids)
        if mine_in:
            warnings.append(f"cycle only through another part's story-id dependency: {', '.join(mine_in[:6])}"
                            f"{' ...' if len(mine_in) > 6 else ''} ({len(comp)} tasks)")

    if errors:
        print(f"FAIL: {len(errors)} problem(s)")
        for e in errors:
            print("  -", e)
        return 1
    for w in warnings:
        print("  warning:", w)
    hours = sum(t["estimate_h"] for t in tasks)
    print(f"CLEAN: {len(tasks)} tasks, {hours} h, {len(scope)} stories, every criterion covered, no cycles")
    return 0


if __name__ == "__main__":
    sys.exit(main())
