"""Validate tracker/tasks-t4.json against SCHEMA.md, BRIEF-TASKS.md, the backlog and the LLD.

Run from this folder after build.py: python validate.py
Prints errors, warnings, the names not yet in the LLD, and totals by layer, agent and release.
"""

from __future__ import annotations

import html
import json
import re
from collections import defaultdict
from pathlib import Path

SP = Path(__file__).resolve().parents[2]
SCOPE = ("E09", "E10", "E11", "E12")
LAYERS = ("BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC")
BUILD = {"BE", "FE", "DB", "AI", "INT", "OPS"}
ESTIMATES = {1, 2, 3, 4, 6, 8, 12, 16}
KEYS = {"id", "story", "layer", "title", "detail", "agent", "estimate_h", "depends_on", "acs"}
RELEASE_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3}
LAYER_AGENTS = {
    "BE": {"slotsense-backend-engineer"},
    "FE": {"slotsense-ui-designer", "slotsense-frontend-engineer"},
    "DB": {"slotsense-database-engineer"},
    "AI": {"slotsense-ai-engineer"},
    "INT": {"slotsense-integration-engineer"},
    "OPS": {"slotsense-devops-engineer"},
    "SEC": {"slotsense-security-engineer", "slotsense-healthcare-compliance-analyst"},
    "QA": {"slotsense-qa-engineer"},
}
BANNED_WORDS = ("world-class", "seamless", "robust", "cutting-edge", "leverage", "best-in-class",
                "state-of-the-art", "revolutionary", "effortless", "context7")
SEC_TRIGGER = re.compile(r"tenant B|audit|upload|photo|webhook|recording|OTP|identity|phone|paise|fee|"
                         r"transcript|erasure|\bAI\b|LLM|model|Presidio|consent|Langfuse|signature|"
                         r"date of birth|caller", re.I)


def load_backlog() -> dict[str, dict]:
    out = {}
    for name in ("part-a.json", "part-b.json", "part-c.json"):
        for epic in json.loads((SP / "backlog" / name).read_text(encoding="utf-8"))["epics"]:
            for s in epic["stories"]:
                out[s["id"]] = s
    return out


def schema_agents() -> set[str]:
    text = (SP / "tracker" / "SCHEMA.md").read_text(encoding="utf-8")
    return set(re.findall(r"`(slotsense-[a-z-]+)`", text))


def lld_tables() -> tuple[set[str], dict[str, str]]:
    notes = json.loads((SP / "lld" / "data" / "notes-a.json").read_text(encoding="utf-8"))
    return {t["name"] for t in notes["tables"]}, notes["aliases"]


def lld_endpoints() -> set[tuple[str, str, str]]:
    found = set()
    markers = [("api-platform", "staff"), ("api-patient-app", "patient"), ("api-ops", "ops"),
               ("api-webhooks", "hooks"), ("api-internal-voice", "internal"), ('id="s7-8"', None)]
    row = re.compile(r'<tr[^>]*><td class="id">(GET|POST|PATCH|PUT|DELETE)</td><td><code>([^<]+)</code>')
    family = None
    for part in sorted((SP / "lld" / "backend").glob("part-0[5-9].html")):
        text = part.read_text(encoding="utf-8")
        events = []
        for marker, fam in markers:
            key = marker if marker.startswith("id=") else f'id="{marker}"'
            for m in re.finditer(re.escape(key), text):
                events.append((m.start(), "marker", fam))
        for m in row.finditer(text):
            events.append((m.start(), "row", (m.group(1), html.unescape(m.group(2)))))
        for _, kind, val in sorted(events, key=lambda e: e[0]):
            if kind == "marker":
                family = val
            elif family is not None:
                found.add((family, val[0], val[1].split("?")[0]))
    return found


def lld_columns() -> dict[str, set[str]]:
    """Columns listed in each `tbl-<name>` spec of the data LLD."""
    doc = "\n".join(f.read_text(encoding="utf-8") for f in sorted((SP / "lld" / "data").glob("part-*.html")))
    anchors = [(m.start(), m.group(1)) for m in re.finditer(r'id="tbl-([a-z_0-9]+)"', doc)]
    out: dict[str, set[str]] = {}
    for i, (pos, name) in enumerate(anchors):
        end = anchors[i + 1][0] if i + 1 < len(anchors) else len(doc)
        out.setdefault(name, set()).update(re.findall(r"<tr><td><code>([a-z_0-9]+)</code></td>", doc[pos:end]))
    return out


RENAMED = ("caller_number_hash", "caller_number_ct", "effective_from_at", "effective_to_at", "UPSTREAM_UNAVAILABLE",
           "ENTITLEMENT_REQUIRED", "ENTITLEMENT_LIMIT_REACHED", "REAUTH_REQUIRED", "second_approver_required",
           "profiles.rating_summaries", "rating_summaries", "ai_conversation")


def lld_ids(prefix: str) -> set[str]:
    names = set()
    pat = re.compile(rf'<tr id="{prefix}-[^"]+"><td class="id">([^<]+)</td>')
    for part in (SP / "lld" / "backend").glob("part-*.html"):
        names.update(html.unescape(n) for n in pat.findall(part.read_text(encoding="utf-8")))
    return names


def main() -> int:
    errors: list[str] = []
    warnings: list[str] = []
    backlog = load_backlog()
    data = json.loads((SP / "tracker" / "tasks-t4.json").read_text(encoding="utf-8"))
    names = json.loads((SP / "tracker" / "src_t4" / "_names.json").read_text(encoding="utf-8"))

    if set(data) != {"part", "tasks"} or data["part"] != "t4":
        errors.append("top level must be {part: 't4', tasks: [...]}")
    tasks = data["tasks"]
    agents_ok = schema_agents()
    by_id: dict[str, dict] = {}
    by_story: dict[str, list[dict]] = defaultdict(list)

    # 1-2. fields, ids, sequence
    for t in tasks:
        if set(t) != KEYS:
            errors.append(f"{t.get('id')}: keys {sorted(set(t) ^ KEYS)} differ from SCHEMA.md")
            continue
        tid, sid = t["id"], t["story"]
        if tid in by_id:
            errors.append(f"{tid}: duplicate id")
        by_id[tid] = t
        by_story[sid].append(t)
        if not re.fullmatch(rf"{re.escape(sid)}-T\d\d", tid):
            errors.append(f"{tid}: id does not match story {sid}")
        if sid[:3] not in SCOPE or sid not in backlog:
            errors.append(f"{tid}: story {sid} not in scope or not in the backlog")
        if t["layer"] not in LAYERS:
            errors.append(f"{tid}: layer {t['layer']}")
        if t["agent"] not in agents_ok:
            errors.append(f"{tid}: agent {t['agent']} not in SCHEMA.md")
        elif t["layer"] in LAYER_AGENTS and t["agent"] not in LAYER_AGENTS[t["layer"]]:
            errors.append(f"{tid}: agent {t['agent']} does not own layer {t['layer']}")
        if t["estimate_h"] not in ESTIMATES:
            errors.append(f"{tid}: estimate {t['estimate_h']}")
        if not isinstance(t["depends_on"], list) or not isinstance(t["acs"], list):
            errors.append(f"{tid}: depends_on and acs must be lists")
        if not t["title"].strip() or len(t["title"]) > 140:
            errors.append(f"{tid}: title empty or longer than 140 characters")
        d = t["detail"]
        if d.count("Done when:") != 1 or not d.rstrip().endswith(".") or d.index("Done when:") < 40:
            errors.append(f"{tid}: detail must end with one 'Done when: ...' sentence")
        text = (t["title"] + " " + d).lower()
        for w in BANNED_WORDS:
            if w in text:
                errors.append(f"{tid}: banned word '{w}'")
    for sid, ts in by_story.items():
        for i, t in enumerate(ts, 1):
            if t["id"] != f"{sid}-T{i:02d}":
                errors.append(f"{t['id']}: expected {sid}-T{i:02d} (sequential in build order)")

    # 3. coverage of stories, QA, SEC, DOC, layers
    scope_stories = [sid for sid in backlog if sid[:3] in SCOPE]
    for sid in scope_stories:
        s = backlog[sid]
        ts = by_story.get(sid, [])
        if not ts:
            errors.append(f"{sid}: no tasks")
            continue
        layers = [t["layer"] for t in ts]
        if layers.count("QA") != 1:
            errors.append(f"{sid}: {layers.count('QA')} QA tasks, expected 1")
        story_text = json.dumps(s, ensure_ascii=False)
        if ("SEC" in s["layers"] or "AI" in s["layers"] or SEC_TRIGGER.search(story_text)) and "SEC" not in layers:
            errors.append(f"{sid}: needs a SEC task (identity, money, personal data, files, webhooks, AI or tenancy)")
        if sid in names["doc_required"] and "DOC" not in layers:
            errors.append(f"{sid}: marked as needing a DOC task but has none")
        if re.match(r"(Set |Choose )", s["title"]) and "DOC" not in layers:
            errors.append(f"{sid}: tenant-setting story without a DOC task")
        for layer in s["layers"]:
            if layer not in layers:
                errors.append(f"{sid}: listed layer {layer} has no task")
        extra = sorted(set(layers) - set(s["layers"]) - {"SEC", "DOC", "QA"})
        if extra:
            warnings.append(f"{sid}: layers added beyond the story's list: {', '.join(extra)}")
        if sum(1 for x in layers if x != "QA") > 8:
            warnings.append(f"{sid}: {len(ts)} tasks (brief: typical 3-8 per story)")

        # 4. acceptance criteria
        all_acs = [f"{sid}-AC{i}" for i in range(1, len(s["acceptance"]) + 1)]
        build_cov = {a for t in ts if t["layer"] in BUILD for a in t["acs"]}
        qa = [t for t in ts if t["layer"] == "QA"]
        for t in ts:
            for a in t["acs"]:
                if a not in all_acs:
                    errors.append(f"{t['id']}: unknown criterion {a}")
        for a in all_acs:
            if a not in build_cov:
                errors.append(f"{a}: not covered by any build task")
        if qa and sorted(qa[0]["acs"]) != sorted(all_acs):
            errors.append(f"{qa[0]['id']}: QA task must list every criterion of {sid}")
        for i, ac in enumerate(s["acceptance"], 1):
            body = " ".join(ac.values())
            for action in re.findall(r"audit entry `([^`]+)`", body):
                if not any(action in t["detail"] for t in ts if t["layer"] in BUILD):
                    errors.append(f"{sid}-AC{i}: audit action `{action}` not named in a build task")
            if "tenant B" in body:
                hits = [t for t in ts if t["layer"] in BUILD and f"{sid}-AC{i}" in t["acs"]]
                if not any("NOT_FOUND" in t["detail"] for t in hits):
                    errors.append(f"{sid}-AC{i}: cross-tenant criterion without a NOT_FOUND build task")
                if not any("cross-tenant" in t["detail"] for t in ts if t["layer"] in ("DB", "BE")):
                    errors.append(f"{sid}-AC{i}: no task names the cross-tenant test")
        for t in ts:
            if t["layer"] == "DB" and "RLS" not in t["detail"] and "features" not in t["detail"]:
                warnings.append(f"{t['id']}: DB task does not mention RLS")

    # 5. dependencies, resolved against every part's tasks (UPDATE-PASS.md section 2)
    other: dict[str, dict] = {}
    for f in sorted((SP / "tracker").glob("tasks-t*.json")):
        if f.name == "tasks-t4.json":
            continue
        for ot in json.loads(f.read_text(encoding="utf-8"))["tasks"]:
            other[ot["id"]] = ot
    every = {**other, **by_id}
    for t in tasks:
        rel = backlog.get(t["story"], {}).get("release", "R9")
        for d in t["depends_on"]:
            if d in every:
                dep_story = every[d]["story"]
                if dep_story == t["story"] and d >= t["id"]:
                    errors.append(f"{t['id']}: depends on later or same task {d} in its story")
            elif re.fullmatch(r"(E\d\d|P\d)-S\d\d", d) and d in backlog:
                dep_story = d
                errors.append(f"{t['id']}: story-id dependency {d}; name the exact task ids it needs")
            else:
                errors.append(f"{t['id']}: dependency {d} does not resolve to a task in any part")
                continue
            dep_rel = backlog[dep_story]["release"]
            if RELEASE_ORDER[dep_rel] > RELEASE_ORDER.get(rel, 9):
                errors.append(f"{t['id']} ({rel}): depends on {d} in later release {dep_rel}")
    # Cycle check over the whole graph; a story-id dependency in another part means all of that story's tasks.
    story_tasks: dict[str, list[str]] = defaultdict(list)
    for tid, tt in every.items():
        story_tasks[tt["story"]].append(tid)

    def edges(n: str) -> list[str]:
        out = []
        for d in every[n]["depends_on"]:
            if d in every:
                out.append(d)
            elif d in story_tasks:
                out.extend(story_tasks[d])
        return out

    state: dict[str, int] = {}
    cycles: set[str] = set()
    for root in sorted(every):
        if state.get(root):
            continue
        stack = [(root, iter(edges(root)))]
        path = [root]
        state[root] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[node] = 2
                stack.pop()
                path.pop()
                continue
            if state.get(nxt) == 1:
                cyc = path[path.index(nxt):] + [nxt]
                if any(c in by_id for c in cyc):
                    cycles.add(" -> ".join(cyc))
            elif not state.get(nxt):
                state[nxt] = 1
                stack.append((nxt, iter(edges(nxt))))
                path.append(nxt)
    for c in sorted(cycles):
        errors.append(f"dependency cycle through a t4 task: {c}")

    # 6. names against the LLD
    tables, aliases = lld_tables()
    all_text = " ".join(t["title"] + " " + t["detail"] for t in tasks)
    for alias, canon in aliases.items():
        if f"`{alias}`" in all_text:
            errors.append(f"alias table name `{alias}` used; the canonical name is `{canon}`")
    for name in names["used"]["tables"]:
        if name not in tables and name not in names["new"]["tables"]:
            errors.append(f"table `{name}` is neither in the data LLD nor declared new")
    for name in names["new"]["tables"]:
        if name in tables:
            errors.append(f"table `{name}` declared new but the data LLD has it")
    eps = lld_endpoints()
    new_eps = set(names["new"]["endpoints"])
    prefix = {"staff": "/api/v1", "patient": "/api/patient/v1", "ops": "/api/ops/v1", "hooks": "",
              "internal": "/internal/v1"}
    for fam, method, path in names["used"]["endpoints"]:
        label = f"{method} {prefix[fam]}{path}"
        path = path.split("?")[0]
        if (fam, method, path) not in eps and label not in new_eps:
            errors.append(f"endpoint {label} is neither in LLD section 7 nor declared new")
        if (fam, method, path) in eps and label in new_eps:
            errors.append(f"endpoint {label} declared new but LLD section 7 has it")
    cols = lld_columns()
    for qual in names["new"]["columns"]:
        tbl, col = qual.split(".")
        if col in cols.get(tbl, set()):
            errors.append(f"column `{qual}` declared new but the data LLD table spec has it")
    for old in RENAMED:
        if f"`{old}`" in all_text:
            errors.append(f"`{old}` was renamed (RENAMES.md); use the LLD name")
    for t in tasks:
        for path in re.findall(r"`(apps/patient/app/[^`]+)`", t["detail"]):
            if not path.startswith("apps/patient/app/[lang]/"):
                errors.append(f"{t['id']}: patient page path {path} must sit under `apps/patient/app/[lang]/`")
    for kind, prefix_id in (("events", "evt"), ("jobs", "job"), ("queues", "q")):
        known = lld_ids(prefix_id)
        for name in names["used"][kind]:
            if name not in known and name not in names["new"].get(kind, {}):
                errors.append(f"{kind[:-1]} `{name}` is not in LLD section 8")

    # report
    print(f"tasks: {len(tasks)}, stories: {len(by_story)} of {len(scope_stories)} in scope, "
          f"hours: {sum(t['estimate_h'] for t in tasks)}")
    for label, key in (("layer", "layer"), ("agent", "agent")):
        agg: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for t in tasks:
            agg[t[key]][0] += 1
            agg[t[key]][1] += t["estimate_h"]
        print(f"by {label}: " + "; ".join(f"{k} {v[0]} tasks/{v[1]} h" for k, v in sorted(agg.items())))
    agg = defaultdict(lambda: [0, 0])
    for t in tasks:
        r = backlog[t["story"]]["release"]
        agg[r][0] += 1
        agg[r][1] += t["estimate_h"]
    print("by release: " + "; ".join(f"{k} {v[0]} tasks/{v[1]} h" for k, v in sorted(agg.items())))
    agg = defaultdict(lambda: [0, 0])
    for t in tasks:
        agg[t["story"][:3]][0] += 1
        agg[t["story"][:3]][1] += t["estimate_h"]
    print("by epic: " + "; ".join(f"{k} {v[0]} tasks/{v[1]} h" for k, v in sorted(agg.items())))
    for w in warnings:
        print("WARNING:", w)
    for e in errors:
        print("ERROR:", e)
    if errors:
        print(f"FAILED: {len(errors)} errors, {len(warnings)} warnings")
        return 1
    print(f"CLEAN: 0 errors, {len(warnings)} warnings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
