"""Validate the data LLD fragments: python validate_parts.py [first last]

Concatenates ../part-NN.html (default 01..19), then checks with html.parser:
balanced tags (strict: every non-void element closed in order), unique ids,
id conventions (s<N>, s<N>-h, s<N>-<M>, tbl-<table>), and in-page links.
Links to sections owned by other agents (s4, s5 by agent B; s6-s13 by the backend
and frontend LLDs), and links to anchors defined in the backend and frontend parts, are listed
separately, because they resolve only in the assembled document.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
ID_RX = re.compile(r"^(s\d+(-h|-\d+)?|tbl-[a-z][a-z0-9_]*)$")
EXTERNAL_SECTIONS = re.compile(r"^s(4|5|6|7|8|9|10|11|12|13)(-|$)")
_LLD = Path(__file__).resolve().parents[2]
# Anchors defined in the backend and frontend LLD parts (for example job-, evt-, q-): a link to one resolves
# in the assembled document, so it is checked here against the real ids instead of a name pattern.
SIBLING_IDS = {m.group(1) for folder in ("backend", "frontend") for f in sorted((_LLD / folder).glob("part-*.html"))
               for m in re.finditer(r'\bid="([^"]+)"', f.read_text(encoding="utf-8"))}


class Checker(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, int]] = []
        self.ids: Counter[str] = Counter()
        self.links: list[tuple[str, int]] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids[a["id"]] += 1
        if tag == "a" and a.get("href"):
            self.links.append((a["href"], self.getpos()[0]))
        if tag not in VOID:
            self.stack.append((tag, self.getpos()[0]))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()
        else:
            self.errors.append(f"line {self.getpos()[0]}: </{tag}> but open is {self.stack[-1] if self.stack else None}")


def main() -> int:
    first, last = (int(sys.argv[1]), int(sys.argv[2])) if len(sys.argv) > 2 else (1, 19)
    folder = Path(__file__).resolve().parent.parent
    text = "\n".join((folder / f"part-{n:02d}.html").read_text(encoding="utf-8") for n in range(first, last + 1))
    c = Checker()
    c.feed(text)
    c.close()
    problems = list(c.errors[:20])
    if c.stack:
        problems.append(f"unclosed: {c.stack[:10]}")
    problems += [f"duplicate id {k} x{v}" for k, v in c.ids.items() if v > 1]
    problems += [f"id breaks convention: {k}" for k in c.ids if not ID_RX.match(k)]
    external: Counter[str] = Counter()
    for href, line in c.links:
        if not href.startswith("#"):
            continue
        target = href[1:]
        if target in c.ids:
            continue
        if EXTERNAL_SECTIONS.match(target):
            external[target] += 1
        elif target in SIBLING_IDS:
            external[target] += 1
        else:
            problems.append(f"line {line}: unresolved link {href}")
    print(f"parts {first:02d}-{last:02d}: {len(c.ids)} ids, {len(c.links)} links, "
          f"{sum(1 for k in c.ids if k.startswith('tbl-'))} table anchors")
    print("links to sections owned by other agents:", dict(sorted(external.items())))
    for p in problems:
        print("PROBLEM:", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
