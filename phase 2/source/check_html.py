"""Validate Phase 2 HTML documents: balanced tags, unique ids, in-page and cross-document anchors.

Usage: python check_html.py <file.html> [<file.html> ...]
Cross-document links (other.html#id) are checked when the other file is among the arguments
or exists next to the first file.
"""

from __future__ import annotations

import sys
from html.parser import HTMLParser
from pathlib import Path

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
OPTIONAL_CLOSE = {"p", "li", "dt", "dd", "tr", "td", "th", "thead", "tbody", "option"}


class Checker(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, int]] = []
        self.ids: dict[str, int] = {}
        self.dupes: list[str] = []
        self.links: list[tuple[str, int]] = []
        self.errors: list[str] = []
        self.h1 = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line = self.getpos()[0]
        a = dict(attrs)
        if "id" in a and a["id"] is not None:
            if a["id"] in self.ids:
                self.dupes.append(f"{a['id']} (lines {self.ids[a['id']]} and {line})")
            else:
                self.ids[a["id"]] = line
        if tag == "a" and a.get("href"):
            self.links.append((a["href"] or "", line))
        if tag == "h1":
            self.h1 += 1
        if tag not in VOID:
            self.stack.append((tag, line))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if "id" in a and a["id"] is not None:
            self.ids.setdefault(a["id"], self.getpos()[0])

    def handle_endtag(self, tag: str) -> None:
        line = self.getpos()[0]
        if tag in VOID:
            return
        while self.stack and self.stack[-1][0] != tag and self.stack[-1][0] in OPTIONAL_CLOSE:
            self.stack.pop()
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()
        else:
            opened = self.stack[-1] if self.stack else None
            self.errors.append(f"line {line}: </{tag}> does not match open {opened}")


def parse(path: Path) -> Checker:
    c = Checker()
    c.feed(path.read_text(encoding="utf-8"))
    c.close()
    return c


def main(argv: list[str]) -> int:
    files = [Path(p) for p in argv]
    parsed = {p.name: parse(p) for p in files}
    folder = files[0].parent
    bad = 0
    for p in files:
        c = parsed[p.name]
        problems: list[str] = []
        problems += c.errors[:20]
        leftover = [t for t in c.stack if t[0] not in OPTIONAL_CLOSE]
        if leftover:
            problems.append(f"unclosed: {leftover[:10]}")
        if c.dupes:
            problems.append(f"duplicate ids ({len(c.dupes)}): {c.dupes[:15]}")
        if c.h1 != 1:
            problems.append(f"h1 count is {c.h1}")
        missing: list[str] = []
        for href, line in c.links:
            if href.startswith(("http://", "https://", "mailto:")):
                continue
            target, _, frag = href.partition("#")
            if not target:
                if frag and frag not in c.ids:
                    missing.append(f"#{frag} (line {line})")
                continue
            other = parsed.get(target)
            if other is None and (folder / target).exists():
                other = parse(folder / target)
                parsed[target] = other
            if other is None:
                if not (folder / target).exists():
                    missing.append(f"{href} (line {line}, file missing)")
                continue
            if frag and frag not in other.ids:
                missing.append(f"{href} (line {line})")
        if missing:
            problems.append(f"unresolved links ({len(missing)}): {missing[:25]}")
        status = "OK" if not problems else "FAIL"
        print(f"{status} {p.name}: {len(c.ids)} ids, {len(c.links)} links")
        for pr in problems:
            print("   -", pr)
        bad += bool(problems)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
