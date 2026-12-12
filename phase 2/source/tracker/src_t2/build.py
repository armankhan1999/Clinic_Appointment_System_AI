"""Build tracker/tasks-t2.json from the epic modules (run from any directory)."""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import common  # noqa: E402
import e01, e01b, e02, e02b, e05, e05b, e03, e03b  # noqa: E402,F401

OUT = common.SP / "tracker" / "tasks-t2.json"
REQ = HERE / "story_requirements.json"


def main() -> None:
    tasks = common.resolve_refs()
    OUT.write_text(json.dumps({"part": common.PART, "tasks": tasks}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    req = {s.sid: {"sec": s.sec_reason, "doc": s.doc_reason} for s in common.REGISTRY}
    REQ.write_text(json.dumps(req, indent=2) + "\n", encoding="utf-8")

    hours_layer, hours_agent, hours_release = Counter(), Counter(), Counter()
    count_layer, count_agent, count_release = Counter(), Counter(), Counter()
    for t in tasks:
        rel = common.BACKLOG[t["story"]]["release"]
        for c, h, k in ((count_layer, hours_layer, t["layer"]), (count_agent, hours_agent, t["agent"]),
                        (count_release, hours_release, rel)):
            c[k] += 1
            h[k] += t["estimate_h"]
    print(f"wrote {OUT.name}: {len(tasks)} tasks, {sum(t['estimate_h'] for t in tasks)} h, {len(common.REGISTRY)} stories")
    for title, c, h in (("layer", count_layer, hours_layer), ("agent", count_agent, hours_agent),
                        ("release", count_release, hours_release)):
        print(f"\nby {title}:")
        for k in sorted(c):
            print(f"  {k:42s} {c[k]:4d} tasks {h[k]:6d} h")
    by_epic = defaultdict(lambda: [0, 0])
    for t in tasks:
        by_epic[t["story"][:3]][0] += 1
        by_epic[t["story"][:3]][1] += t["estimate_h"]
    print("\nby epic:", {k: tuple(v) for k, v in by_epic.items()})
    print("\nnames not in the LLD (kind: name -> stories):")
    for kind, names in common.NOT_IN_LLD.items():
        for name in sorted(names):
            print(f"  {kind:8s} {name}  <- {', '.join(sorted(names[name]))}")


if __name__ == "__main__":
    main()
