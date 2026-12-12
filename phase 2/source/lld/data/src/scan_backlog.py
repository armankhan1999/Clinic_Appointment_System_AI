"""Scan the backlog JSON for data needs: story titles per epic and backticked snake_case names.

Usage: python scan_backlog.py titles | names | grep <regex> [epic]
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

BACKLOG = Path(__file__).resolve().parents[3] / "backlog"


def epics():
    for part in ("part-a.json", "part-b.json", "part-c.json"):
        data = json.loads((BACKLOG / part).read_text(encoding="utf-8"))
        for e in data.get("epics", []):
            yield part, e


def story_text(s: dict) -> str:
    bits = [s.get("title", ""), s.get("i_want", ""), s.get("so_that", ""), s.get("notes", "")]
    for ac in s.get("acceptance", []):
        bits += [ac.get("given", ""), ac.get("when", ""), ac.get("then", "")]
    return " ".join(bits)


def main() -> None:
    mode = sys.argv[1]
    if mode == "titles":
        for part, e in epics():
            print(f"## {e['id']} ({part}) {e['title']} | settings: {e.get('tenant_settings', '')} | metered: {e.get('metered', '')}")
            for s in e.get("stories", []):
                print(f"  {s['id']} {s['title']}")
    elif mode == "names":
        c: Counter[str] = Counter()
        for _, e in epics():
            blob = json.dumps(e, ensure_ascii=False)
            for m in re.findall(r"`([a-z][a-z0-9_]{2,60})`", blob):
                c[m] += 1
        for k, v in sorted(c.items()):
            print(f"{k} {v}")
    elif mode == "grep":
        rx = re.compile(sys.argv[2], re.I)
        only = sys.argv[3] if len(sys.argv) > 3 else None
        for _, e in epics():
            if only and e["id"] != only:
                continue
            for s in e.get("stories", []):
                t = story_text(s)
                for m in rx.finditer(t):
                    a, b = max(0, m.start() - 120), min(len(t), m.end() + 120)
                    print(f"{s['id']}: ...{t[a:b]}...")


if __name__ == "__main__":
    main()


def brief(ids: list[str]) -> None:
    for _, e in epics():
        if e["id"] not in ids:
            continue
        print(f"## {e['id']} in_scope: " + " | ".join(e.get("in_scope", [])))
        for s in e.get("stories", []):
            print(f"  {s['id']}: {s.get('i_want', '')}")


if __name__ == "__main__" and sys.argv[1] == "brief":
    brief(sys.argv[2:])
