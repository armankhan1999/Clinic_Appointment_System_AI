"""Search the backlog: python bl.py <regex> [story-id-prefix]. Prints matching story ACs and notes."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "backlog"


def stories():
    for f in ("part-a.json", "part-b.json", "part-c.json"):
        d = json.loads((ROOT / f).read_text(encoding="utf-8"))
        for e in d["epics"]:
            for s in e["stories"]:
                yield e, s


def main() -> None:
    pat = re.compile(sys.argv[1], re.I)
    prefix = sys.argv[2] if len(sys.argv) > 2 else ""
    for _e, s in stories():
        if not s["id"].startswith(prefix):
            continue
        hits = []
        for i, ac in enumerate(s.get("acceptance", []), 1):
            text = f"G: {ac.get('given','')} W: {ac.get('when','')} T: {ac.get('then','')}"
            if pat.search(text):
                hits.append(f"  AC{i}: {text}")
        notes = s.get("notes") or ""
        if pat.search(notes):
            hits.append(f"  NOTES: {notes}")
        head = f"{s['id']} {s['title']}"
        if pat.search(head) and not hits:
            hits.append("  (title match)")
        if hits:
            print(head)
            print("\n".join(hits))


if __name__ == "__main__":
    main()
