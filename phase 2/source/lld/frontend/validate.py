"""Check the frontend LLD fragments: balanced tags, unique ids, resolvable in-page links, stray ampersands."""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
EXTERNAL_ANCHOR = re.compile(r"^#(tbl-[a-z0-9_]+|api-[a-z0-9-]+|evt-[a-z0-9._-]+|q-[a-z0-9-]+|s\d+(-\d+)?|s\d+-h)$")


class Checker(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, int]] = []
        self.ids: dict[str, int] = {}
        self.dupes: list[str] = []
        self.links: list[tuple[str, int]] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line = self.getpos()[0]
        a = dict(attrs)
        if a.get("id"):
            if a["id"] in self.ids:
                self.dupes.append(f"{a['id']} (lines {self.ids[a['id']]} and {line})")
            else:
                self.ids[a["id"]] = line
        if tag == "a" and a.get("href"):
            self.links.append((a["href"] or "", line))
        if tag not in VOID:
            self.stack.append((tag, line))

    def handle_endtag(self, tag: str) -> None:
        line = self.getpos()[0]
        if tag in VOID:
            return
        if not self.stack:
            self.errors.append(f"line {line}: stray </{tag}>")
            return
        top, top_line = self.stack[-1]
        if top == tag:
            self.stack.pop()
        else:
            self.errors.append(f"line {line}: </{tag}> closes <{top}> opened at line {top_line}")


def main() -> int:
    folder = Path(sys.argv[1])
    parts = sorted(folder.glob("part-*.html"))
    text = "".join(p.read_text(encoding="utf-8") for p in parts)
    checker = Checker()
    checker.feed(text)
    checker.close()
    problems: list[str] = list(checker.errors)
    problems += [f"unclosed <{t}> from line {ln}" for t, ln in checker.stack]
    problems += [f"duplicate id {d}" for d in checker.dupes]
    for href, line in checker.links:
        if not href.startswith("#"):
            continue
        target = href[1:]
        if target in checker.ids:
            continue
        if EXTERNAL_ANCHOR.match(href) and not re.match(r"^#s1[23](-|$)", href):
            continue
        problems.append(f"line {line}: unresolved link {href}")
    for m in re.finditer(r"&(?!amp;|lt;|gt;|quot;|#\d+;|#x[0-9a-fA-F]+;|nbsp;)", text):
        line = text.count("\n", 0, m.start()) + 1
        problems.append(f"line {line}: bare ampersand")
    required = ["s12", "s12-h", "s13", "s13-h"] + [f"s12-{i}" for i in range(1, 20)] + [f"s13-{i}" for i in range(1, 12)]
    seqs = ["seq-whatsapp-booking", "seq-pay-to-confirm", "seq-abha-scan-share", "seq-voice-call", "seq-staff-sso-login",
            "seq-tenant-onboarding", "seq-dpdp-erasure", "seq-his-hold-confirm", "seq-waitlist-autofill", "seq-prescription-delivery"]
    problems += [f"missing id {i}" for i in required + seqs if i not in checker.ids]
    tables = sorted({h[5:] for h, _ in checker.links if h.startswith("#tbl-")})
    apis = sorted({h[1:] for h, _ in checker.links if h.startswith("#api-")})
    print(json.dumps({"parts": [p.name for p in parts], "ids": len(checker.ids), "links": len(checker.links),
                      "tables": tables, "api_groups": apis, "problems": problems}, indent=1))
    meta_path = folder / "meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        missing_t = sorted(set(tables) - set(meta.get("tables", [])))
        extra_t = sorted(set(meta.get("tables", [])) - set(tables))
        missing_a = sorted(set(apis) - set(meta.get("api_groups", [])))
        print(json.dumps({"meta_tables_missing": missing_t, "meta_tables_unlinked": extra_t, "meta_api_missing": missing_a}))
        if missing_t or missing_a:
            return 1
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
