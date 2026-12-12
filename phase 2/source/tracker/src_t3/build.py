"""Build tracker/tasks-t3.json from the epic modules (E04, E06, E07, E08).

Run from anywhere: python "phase 2/source/tracker/src_t3/build.py"
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import e04a  # noqa: E402
import e04b  # noqa: E402
import e06a  # noqa: E402
import e06b  # noqa: E402
import e07a  # noqa: E402
import e07b  # noqa: E402
import e08a  # noqa: E402
import e08b  # noqa: E402

OUT = HERE.parent / "tasks-t3.json"


def main() -> None:
    tasks = []
    for mod in (e04a, e04b, e06a, e06b, e07a, e07b, e08a, e08b):
        tasks.extend(mod.TASKS)
    OUT.write_text(json.dumps({"part": "t3", "tasks": tasks}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT} with {len(tasks)} tasks")


if __name__ == "__main__":
    main()
