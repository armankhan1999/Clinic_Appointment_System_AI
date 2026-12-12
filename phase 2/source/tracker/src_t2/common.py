"""Shared helpers for the t2 task generator (E01, E02, E05, E03).

Every name check reads the current LLD files, so the build reports which
tables, endpoints, problem codes and events are not yet in the LLD.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

SP = Path(__file__).resolve().parents[2]
PART = "t2"
SCOPE_EPICS = ("E01", "E02", "E05", "E03")
RELEASE_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3}

BE = "slotsense-backend-engineer"
DBA = "slotsense-database-engineer"
FEE = "slotsense-frontend-engineer"
UI = "slotsense-ui-designer"
AIE = "slotsense-ai-engineer"
INTE = "slotsense-integration-engineer"
OPSE = "slotsense-devops-engineer"
SECE = "slotsense-security-engineer"
COMP = "slotsense-healthcare-compliance-analyst"
QAE = "slotsense-qa-engineer"
PO = "slotsense-product-owner"
ARCH = "slotsense-solution-architect"


def _load_backlog() -> dict[str, dict]:
    stories: dict[str, dict] = {}
    for name in ("part-a.json", "part-b.json", "part-c.json"):
        data = json.loads((SP / "backlog" / name).read_text(encoding="utf-8"))
        for epic in data["epics"]:
            for s in epic["stories"]:
                stories[s["id"]] = {
                    "epic": epic["id"],
                    "release": s["release"],
                    "layers": list(s["layers"]),
                    "n_acs": len(s["acceptance"]),
                    "title": s["title"],
                    "depends_on": list(s["depends_on"]),
                }
    return stories


BACKLOG = _load_backlog()
SCOPE_STORIES = [sid for sid, s in BACKLOG.items() if s["epic"] in SCOPE_EPICS]


def _strip(raw: str) -> str:
    raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw))


def _load_tables() -> tuple[set[str], dict[str, str]]:
    notes = json.loads((SP / "lld" / "data" / "notes-a.json").read_text(encoding="utf-8"))
    return {t["name"] for t in notes["tables"]}, dict(notes["aliases"])


CANON_TABLES, TABLE_ALIASES = _load_tables()


def _load_endpoints() -> dict[str, set[str]]:
    text = ""
    for n in range(5, 10):
        text += (SP / "lld" / "backend" / f"part-{n:02d}.html").read_text(encoding="utf-8")
    cuts = {k: text.find(f'id="{k}"') for k in ("s7-4", "s7-5", "s7-6", "s7-7", "s7-8")}
    spans = {
        "staff": text[: cuts["s7-4"]],
        "patient": text[cuts["s7-4"] : cuts["s7-5"]],
        "ops": text[cuts["s7-5"] : cuts["s7-6"]],
        "hooks": text[cuts["s7-6"] : cuts["s7-7"]],
        "internal": text[cuts["s7-7"] : cuts["s7-8"]],
    }
    out: dict[str, set[str]] = {}
    row = re.compile(r"<tr[^>]*>\s*<td[^>]*>(GET|POST|PUT|PATCH|DELETE)</td>\s*<td[^>]*>(.*?)</td>", re.S)
    for fam, chunk in spans.items():
        found = set()
        for m in row.finditer(chunk):
            path = _strip(m.group(2)).strip()
            path = path.replace("(P1)", "").split("?")[0].strip()
            found.add(f"{m.group(1)} {_norm_path(path)}")
        out[fam] = found
    return out


def _norm_path(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path.strip().rstrip("/"))


ENDPOINTS = _load_endpoints()
PREFIXES = (
    ("/api/patient/v1", "patient"),
    ("/api/ops/v1", "ops"),
    ("/api/v1", "staff"),
    ("/internal/v1", "internal"),
    ("/v1/", "hooks"),
)


def _load_codes() -> set[str]:
    text = ""
    for n in (27, 28):
        text += _strip((SP / "lld" / "backend" / f"part-{n:02d}.html").read_text(encoding="utf-8"))
    return set(re.findall(r"\b([A-Z][A-Z0-9_]{2,})\b", text))


PROBLEM_CODES = _load_codes()
CODE_MAP = {  # backlog spelling -> wire code where they differ (LLD 11.1, BE-32)
    "entitlement_missing": "FEATURE_NOT_IN_PLAN",
}


def _load_events() -> set[str]:
    names = set()
    for f in (SP / "lld" / "backend").glob("part-*.html"):
        names |= set(re.findall(r'id="evt-([a-z0-9_]+)"', f.read_text(encoding="utf-8")))
    return names


EVENTS = _load_events()

NOT_IN_LLD: dict[str, dict[str, set[str]]] = {
    "table": {}, "endpoint": {}, "code": {}, "event": {},
}
_CURRENT_STORY: list[str] = [""]


def _note(kind: str, name: str) -> None:
    NOT_IN_LLD[kind].setdefault(name, set()).add(_CURRENT_STORY[0])


def T(*names: str) -> str:
    """Backticked canonical table names; aliases are an error."""
    out = []
    for n in names:
        bare = n.split(".")[-1]
        if bare in TABLE_ALIASES:
            raise ValueError(f"alias table name {bare!r}; use {TABLE_ALIASES[bare]!r}")
        if bare not in CANON_TABLES:
            _note("table", bare)
        out.append(f"`{n}`")
    return ", ".join(out)


def EP(*specs: str) -> str:
    """Backticked endpoints such as 'POST /api/v1/branches'."""
    out = []
    for spec in specs:
        method, path = spec.split(" ", 1)
        fam = next((f for p, f in PREFIXES if path.startswith(p)), None)
        if fam is None:
            raise ValueError(f"unknown API family for {spec!r}")
        rel = path
        for p, f in PREFIXES:
            if f == fam and path.startswith(p):
                rel = path[len(p):] if fam != "hooks" else path
                break
        if fam != "hooks" and not rel.startswith("/"):
            rel = "/" + rel
        key = f"{method} {_norm_path(rel)}"
        if key not in ENDPOINTS[fam]:
            _note("endpoint", spec)
        out.append(f"`{spec}`")
    return ", ".join(out)


def P(code: str, status: int | None = None) -> str:
    """Problem code: backlog lower case -> wire UPPER_SNAKE (BE-32)."""
    wire = CODE_MAP.get(code, code.upper())
    if wire not in PROBLEM_CODES:
        _note("code", wire)
    head = f"{status} " if status else ""
    if wire.lower() == code:
        return f"{head}`{wire}`"
    return f"{head}`{wire}` (backlog `{code}`)"


def EV(*names: str) -> str:
    out = []
    for n in names:
        if n.replace(".", "_") not in EVENTS:
            _note("event", n)
        out.append(f"`{n}`")
    return ", ".join(out)


class Story:
    """Collects one story's tasks in build order."""

    def __init__(self, sid: str, *, sec: str | None, doc: str | None):
        if sid not in BACKLOG:
            raise KeyError(sid)
        self.sid = sid
        self.meta = BACKLOG[sid]
        self.sec_reason = sec
        self.doc_reason = doc
        self.tasks: list[dict] = []
        self.tags: dict[str, str] = {}
        _CURRENT_STORY[0] = sid
        REGISTRY.append(self)

    def _acs(self, acs) -> list[str]:
        out = []
        for a in acs:
            if not 1 <= a <= self.meta["n_acs"]:
                raise ValueError(f"{self.sid}: no AC{a}")
            out.append(f"{self.sid}-AC{a}")
        return out

    def t(self, layer, agent, hours, title, detail, acs=(), deps=(), tag=None) -> str:
        _CURRENT_STORY[0] = self.sid
        tid = f"{self.sid}-T{len(self.tasks) + 1:02d}"
        ac_ids = self._acs(acs)
        if agent == FEE and not re.search(r"(apps|packages)/", detail):
            app = FE_CLIENT_HOME.get(self.sid, "`apps/web/lib/api/`")
            detail = f"In `packages/api-client`, `packages/schemas` and {app}: {detail}"
        cut = detail.rfind("Done when:")
        if layer != "QA" and cut >= 0 and "AC" not in detail[cut:] and ac_ids:
            nums = ", ".join(a.rsplit("-", 1)[1] for a in ac_ids)
            detail = detail.rstrip().rstrip(".") + f" ({nums})."
        self.tasks.append({
            "id": tid, "story": self.sid, "layer": layer, "title": title,
            "detail": detail, "agent": agent, "estimate_h": hours,
            "depends_on": list(deps), "acs": ac_ids,
        })
        if tag:
            if tag in self.tags:
                raise ValueError(f"{self.sid}: duplicate tag {tag}")
            self.tags[tag] = tid
        return tid

    def qa(self, hours, detail, deps=()) -> str:
        return self.t("QA", QAE, hours, f"Automate every acceptance criterion of {self.sid}",
                      detail, acs=range(1, self.meta["n_acs"] + 1), deps=deps, tag="qa")


REGISTRY: list[Story] = []

# Where a story's frontend data layer lives when the task text does not say (frontend LLD 12.4, 12.7).
_OPS = "`apps/ops/lib/api/`"
_BOTH = "`apps/ops/lib/api/` and `apps/web/lib/api/`"
FE_CLIENT_HOME = {
    "E05-S02": _OPS, "E05-S03": _BOTH, "E05-S04": _BOTH, "E05-S09": _BOTH, "E05-S10": _OPS,
    "E05-S11": _BOTH, "E05-S12": _OPS, "E03-S11": _BOTH,
}


def ref(story: str, tag: str) -> str:
    """Lazy cross-story reference, resolved after every module has loaded."""
    return f"@{story}:{tag}"


def resolve_refs() -> list[dict]:
    by_story = {s.sid: s for s in REGISTRY}
    tasks = []
    for s in REGISTRY:
        for t in s.tasks:
            deps = []
            for d in t["depends_on"]:
                if d.startswith("@"):
                    st, tag = d[1:].split(":")
                    deps.append(by_story[st].tags[tag])
                else:
                    deps.append(d)
            t["depends_on"] = deps
            tasks.append(t)
    return tasks
