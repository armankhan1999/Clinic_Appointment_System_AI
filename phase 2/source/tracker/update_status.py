"""Record task progress in tracker/status.json and re-render the published task tracker.

Usage (from the repository root):
  python "phase 2/source/tracker/update_status.py" set E07-S01-T01 E07-S01-T02 --status done --commit abc1234 \
      --note "tests/integration/test_x.py passed (12 tests)"
  python "phase 2/source/tracker/update_status.py" show E07-S01-T01

Statuses: todo, doing, review, blocked, deferred, done. `done` requires --commit and --note (the evidence).
Every change also appends a line to the change log shown on the tracker page.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
STATUS_FILE = HERE / "status.json"
PAGE = SOURCE.parent / "SlotSense-AI-Phase-2-Task-Tracker.html"
ALLOWED = ("todo", "doing", "review", "blocked", "deferred", "done")


def load() -> dict:
    if STATUS_FILE.exists():
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    return {"tasks": {}, "log": []}


def known_task_ids() -> set[str]:
    ids: set[str] = set()
    for p in sorted(HERE.glob("tasks-*.json")):
        ids.update(t["id"] for t in json.loads(p.read_text(encoding="utf-8"))["tasks"])
    return ids


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("set")
    s.add_argument("ids", nargs="+")
    s.add_argument("--status", required=True, choices=ALLOWED)
    s.add_argument("--commit", default="")
    s.add_argument("--note", default="")
    s.add_argument("--no-render", action="store_true")
    g = sub.add_parser("show")
    g.add_argument("ids", nargs="+")
    args = ap.parse_args()

    data = load()
    if args.cmd == "show":
        for i in args.ids:
            print(i, json.dumps(data["tasks"].get(i, {"status": "todo"})))
        return 0

    unknown = sorted(set(args.ids) - known_task_ids())
    if unknown:
        print(f"unknown task ids: {unknown}", file=sys.stderr)
        return 2
    if args.status == "done" and (not args.commit or not args.note):
        print("status done needs --commit and --note with the evidence", file=sys.stderr)
        return 2
    if args.status in ("blocked", "deferred") and not args.note:
        print(f"status {args.status} needs --note with the reason", file=sys.stderr)
        return 2
    today = dt.date.today().strftime("%d %b %Y")
    for i in args.ids:
        data["tasks"][i] = {"status": args.status, "date": today, "commit": args.commit, "note": args.note}
    data["log"].append({"date": today, "tasks": args.ids, "status": args.status, "commit": args.commit, "note": args.note})
    STATUS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(args.ids)} task(s) -> {args.status}")
    if not args.no_render:
        r = subprocess.run([sys.executable, str(SOURCE / "render_tracker.py"), str(PAGE)], cwd=SOURCE)
        return r.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
