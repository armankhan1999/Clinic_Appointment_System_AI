"""Build tracker/tasks-t1.json from the epic modules (P1-P8).

Run from anywhere: `python tracker/src_t1/build.py`.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import common  # noqa: E402
import p1a, p1b, p2a, p2b, p3a, p3b, p4a, p4b, p5a, p5b, p6a, p6b, p7a, p7b, p8a, p8b  # noqa: E401,E402,F401

OUT = common.SOURCE / "tracker" / f"tasks-{common.PART}.json"


def main() -> None:
    order = {sid: i for i, sid in enumerate(common.STORIES)}
    tasks = sorted(common.all_tasks(), key=lambda x: (order[x["story"]], x["id"]))
    OUT.write_text(json.dumps({"part": common.PART, "tasks": tasks}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    stories = Counter(x["story"] for x in tasks)
    hours = sum(x["estimate_h"] for x in tasks)
    print(f"wrote {OUT.name}: {len(tasks)} tasks, {len(stories)} stories, {hours} h")


if __name__ == "__main__":
    main()
