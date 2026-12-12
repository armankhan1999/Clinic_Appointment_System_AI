"""Check agent A's fragments (part-01..part-19): balanced tags, unique ids, in-page and backlog links.

Links to sections 6-14 (agent B) and to the HLD are listed, not failed, because those files are written elsewhere.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SOURCE))
from check_html import OPTIONAL_CLOSE, Checker  # noqa: E402

SEC = SOURCE / "security"
BACKLOG = SOURCE / "out" / "SlotSense-AI-Phase-2-Product-Backlog.html"
B_OWNED = re.compile(r"^(s([6-9]|1[0-4])(-.*)?|RR-\d+|Q-SEC-\d+|CM-\d+|OI-\d+)$")


def main() -> int:
    parts = [SEC / f"part-{n:02d}.html" for n in range(1, 20)]
    html = "\n".join(p.read_text(encoding="utf-8") for p in parts)
    c = Checker()
    c.feed(html)
    c.close()
    problems: list[str] = []
    problems += c.errors[:20]
    leftover = [t for t in c.stack if t[0] not in OPTIONAL_CLOSE]
    if leftover:
        problems.append(f"unclosed: {leftover[:10]}")
    if c.dupes:
        problems.append(f"duplicate ids: {c.dupes[:15]}")
    if c.h1:
        problems.append(f"fragments contain {c.h1} h1 elements (must be 0)")
    backlog_ids: set[str] = set()
    if BACKLOG.exists():
        bc = Checker()
        bc.feed(BACKLOG.read_text(encoding="utf-8"))
        backlog_ids = set(bc.ids)
    missing, b_links, hld, ext = [], set(), set(), 0
    for href, line in c.links:
        if href.startswith(("http://", "https://")):
            ext += 1
            continue
        target, _, frag = href.partition("#")
        if not target:
            if frag in c.ids:
                continue
            if B_OWNED.match(frag):
                b_links.add(frag)
            else:
                missing.append(f"#{frag} (line {line})")
        elif target == "SlotSense-AI-Phase-2-Product-Backlog.html":
            if backlog_ids and frag not in backlog_ids:
                missing.append(f"{href} (line {line})")
        elif target == "SlotSense-AI-Phase-2-HLD.html":
            hld.add(frag)
        else:
            missing.append(f"{href} (line {line}, unexpected file)")
    if missing:
        problems.append(f"unresolved links ({len(missing)}): {missing[:25]}")
    sections = re.findall(r'<section id="(s\d+)"', html)
    print(f"sections: {sections}; ids: {len(c.ids)}; links: {len(c.links)} ({ext} external)")
    print(f"links to agent B's sections (resolve after assembly): {sorted(b_links)}")
    print(f"HLD anchors referenced: {sorted(hld)}")
    print("backlog anchors checked against:", BACKLOG.name if backlog_ids else "MISSING")
    for p in problems:
        print("FAIL", p)
    print("OK" if not problems else "FAILED")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
