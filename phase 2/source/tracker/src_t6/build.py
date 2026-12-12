"""Build tracker/tasks-t6.json from the epic modules e18-e22.

Run: python tracker/src_t6/build.py   (from the phase 2/source folder or anywhere)
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SP = HERE.parent.parent
OUT = SP / "tracker" / "tasks-t6.json"
sys.path.insert(0, str(HERE))

from common import AGENTS, EXT  # noqa: E402

MODULES = ["e18", "e19", "e20", "e21", "e22"]


def backlog_ac_counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    for part in ("a", "b", "c"):
        data = json.loads((SP / "backlog" / f"part-{part}.json").read_text(encoding="utf-8"))
        for epic in data["epics"]:
            for story in epic["stories"]:
                counts[story["id"]] = len(story["acceptance"])
    return counts


def build() -> dict:
    ac_counts = backlog_ac_counts()
    epics = [importlib.import_module(name).EPIC for name in MODULES]

    ids: dict[tuple[str, str], str] = {}
    for epic in epics:
        for sb in epic.stories:
            for i, ts in enumerate(sb.tasks, 1):
                key = (sb.sid, ts.key)
                if key in ids:
                    raise SystemExit(f"duplicate task key {key}")
                ids[key] = f"{sb.sid}-T{i:02d}"

    tasks = []
    for epic in epics:
        for sb in epic.stories:
            if sb.sid not in ac_counts:
                raise SystemExit(f"{sb.sid} is not in the backlog")
            for i, ts in enumerate(sb.tasks, 1):
                tid = f"{sb.sid}-T{i:02d}"
                deps: list[str] = []
                for ref in ts.deps:
                    if ref.startswith(":"):
                        key = (sb.sid, ref[1:])
                    elif ":" in ref:
                        story, k = ref.split(":", 1)
                        key = (story, k)
                    elif ref in EXT:
                        deps.extend(x for x in EXT[ref] if x not in deps)
                        continue
                    else:
                        if ref not in deps:
                            deps.append(ref)
                        continue
                    if key not in ids:
                        raise SystemExit(f"{tid}: unresolved reference {ref}")
                    if ids[key] not in deps:
                        deps.append(ids[key])
                n = ac_counts[sb.sid]
                nums = list(range(1, n + 1)) if ts.acs == "all" else list(ts.acs)
                tasks.append(
                    {
                        "id": tid,
                        "story": sb.sid,
                        "layer": ts.layer,
                        "title": ts.title,
                        "detail": " ".join(ts.detail.split()),
                        "agent": AGENTS[ts.who],
                        "estimate_h": ts.est,
                        "depends_on": deps,
                        "acs": [f"{sb.sid}-AC{x}" for x in nums],
                    }
                )
    return {"part": "t6", "tasks": tasks}


def main() -> None:
    doc = build()
    OUT.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT} with {len(doc['tasks'])} tasks")


if __name__ == "__main__":
    main()
