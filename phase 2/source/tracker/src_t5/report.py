"""Print the t5 summary the briefs ask for (run after build.py and validate.py)."""

from __future__ import annotations

import json
import re
from collections import Counter

from common import EPICS, PART, SP
from gaps import CRITERIA_ATTENTION, CROSS_PART_NOTES, JUDGEMENT_CALLS, NOT_IN_LLD_OTHER, NOT_IN_LLD_TABLES

TASK_RE = re.compile(r"^(E\d{2}|P\d)-S\d{2}-T\d{2}$")


def main() -> None:
    backlog: dict[str, dict] = {}
    for name in ("part-a.json", "part-b.json", "part-c.json"):
        for epic in json.loads((SP / "backlog" / name).read_text(encoding="utf-8"))["epics"]:
            for st in epic["stories"]:
                backlog[st["id"]] = st
    tasks = json.loads((SP / "tracker" / f"tasks-{PART}.json").read_text(encoding="utf-8"))["tasks"]

    def table(title: str, key) -> None:
        count: Counter[str] = Counter()
        hours: Counter[str] = Counter()
        for t in tasks:
            k = key(t)
            count[k] += 1
            hours[k] += t["estimate_h"]
        print(f"\n{title}")
        for k in sorted(count):
            print(f"  {k:45s} {count[k]:4d} tasks {hours[k]:6d} h")

    print(f"{len(tasks)} tasks, {sum(t['estimate_h'] for t in tasks)} h, {len({t['story'] for t in tasks})} stories")
    table("By layer", lambda t: t["layer"])
    table("By agent", lambda t: t["agent"])
    table("By release", lambda t: backlog[t["story"]]["release"])
    table("By epic", lambda t: t["story"][:3])

    cross = [(t["id"], d) for t in tasks for d in t["depends_on"] if TASK_RE.match(d) and d[:3] not in EPICS]
    print(f"\nCross-part task-id dependencies: {len(cross)} edges from "
          f"{len({x for x, _ in cross})} tasks to {len({d for _, d in cross})} tasks of other parts")

    po = (SP / "tracker" / "PO-CHANGES.md").read_text(encoding="utf-8")
    changed_acs = set(re.findall(r"^- ((?:E1[3-7])-S\d{2}-AC\d+)", po, flags=re.M))
    touched = sorted(t["id"] for t in tasks if changed_acs & set(t["acs"]))
    print(f"Reworded criteria in scope: {len(changed_acs)}; tasks carrying one: {len(touched)}")
    print(f"Names still not in the LLD: {len(NOT_IN_LLD_TABLES)} schema items, {len(NOT_IN_LLD_OTHER)} other")
    print(f"Judgement calls: {len(JUDGEMENT_CALLS)}; criteria needing attention: {len(CRITERIA_ATTENTION)}; "
          f"cross-part notes: {len(CROSS_PART_NOTES)}")


if __name__ == "__main__":
    main()
