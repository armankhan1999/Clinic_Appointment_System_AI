"""Check LLD-data fragments: balanced tags, unique ids, id conventions, links.

Usage: python check_parts.py [part-NN.html ...]   (default: every part-*.html in the data folder)
In-page links (#id) resolve against ids in all LLD fragments (data, backend, frontend), because the
coordinator assembles them into one document. Cross-document links are checked against the HLD
fragments and the backlog JSON ids where those exist.
"""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent
SOURCE = DATA.parent.parent
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
OPTIONAL_CLOSE = {"p", "li", "dt", "dd", "tr", "td", "th", "thead", "tbody", "option"}
ID_RULES = [
    r"s\d+", r"s\d+-h", r"s\d+-\d+", r"tbl-[a-z0-9_]+", r"api-[a-z0-9_-]+", r"evt-[a-z0-9_.]+",
    r"q-[a-z0-9-]+", r"job-[a-z0-9-]+",
]
ID_OK = re.compile("^(?:" + "|".join(ID_RULES) + ")$")


class Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, int]] = []
        self.ids: list[tuple[str, int]] = []
        self.links: list[tuple[str, int]] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        line = self.getpos()[0]
        if a.get("id"):
            self.ids.append((a["id"] or "", line))
        if tag == "a" and a.get("href"):
            self.links.append((a["href"] or "", line))
        if tag not in VOID:
            self.stack.append((tag, line))

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID:
            return
        while self.stack and self.stack[-1][0] != tag and self.stack[-1][0] in OPTIONAL_CLOSE:
            self.stack.pop()
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()
        else:
            self.errors.append(f"line {self.getpos()[0]}: </{tag}> does not match {self.stack[-1:] }")


def ids_in(paths: list[Path]) -> set[str]:
    found: set[str] = set()
    for p in paths:
        found.update(re.findall(r'\bid="([^"]+)"', p.read_text(encoding="utf-8")))
    return found


def backlog_ids() -> set[str]:
    out: set[str] = set()
    for name in ("part-a.json", "part-b.json", "part-c.json"):
        f = SOURCE / "backlog" / name
        if not f.exists():
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        out.update(n["id"] for n in d.get("nfrs", []))
        for e in d.get("epics", []):
            out.add(e["id"])
            out.update(s["id"] for s in e.get("stories", []))
    return out


def main(argv: list[str]) -> int:
    parts = [Path(a) for a in argv] if argv else sorted(DATA.glob("part-*.html"))
    text = "\n".join(p.read_text(encoding="utf-8") for p in parts)
    parser = Parser()
    parser.feed(text)
    parser.close()
    problems = list(parser.errors)
    leftover = [t for t in parser.stack if t[0] not in OPTIONAL_CLOSE]
    if leftover:
        problems.append(f"unclosed tags: {leftover[:10]}")
    seen: dict[str, int] = {}
    for i, line in parser.ids:
        if i in seen:
            problems.append(f"duplicate id {i} (lines {seen[i]}, {line})")
        seen[i] = line
        if not ID_OK.match(i):
            problems.append(f"id outside the conventions: {i} (line {line})")
    lld_ids = ids_in(sorted((SOURCE / "lld").glob("*/part-*.html")))
    hld_ids = ids_in(sorted((SOURCE / "hld").glob("part-*.html")))
    bl_ids = backlog_ids()
    unresolved: list[str] = []
    for href, line in parser.links:
        if href.startswith(("http://", "https://", "mailto:")):
            continue
        target, _, frag = href.partition("#")
        if not target:
            if frag not in lld_ids:
                unresolved.append(f"{href} (line {line})")
        elif target == "SlotSense-AI-Phase-2-HLD.html":
            if frag and hld_ids and frag not in hld_ids:
                unresolved.append(f"{href} (line {line})")
        elif target == "SlotSense-AI-Phase-2-Product-Backlog.html":
            if frag and bl_ids and frag not in bl_ids:
                unresolved.append(f"{href} (line {line})")
    if unresolved:
        problems.append(f"unresolved links ({len(unresolved)}): {sorted(set(u.split(' ')[0] for u in unresolved))}")
    print(f"parts: {[p.name for p in parts]}")
    print(f"ids: {len(parser.ids)}, links: {len(parser.links)}")
    for pr in problems:
        print(" -", pr)
    print("OK" if not problems else "FAIL")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
