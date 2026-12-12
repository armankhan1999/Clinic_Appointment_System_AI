"""Render LLD-data section 3 (data model) from the compact ctx-*.txt specs into ../part-03.html ... ../part-19.html.

Line kinds (first token):
  ## <id> | <heading>          h3 subsection
  p <html>                     paragraph
  - <html>                     bullet (consecutive bullets form one list)
  callout <kind> | <label> | <html>
  erd <caption html> ... end   box-drawing diagram (content escaped)
  code <caption html> ... end  SQL example (content escaped)
  grid <caption> ... end       table; rows are "| a | b |", first row is the header
  T <name> | <schema> | <profile> | <rls> | <retention> | <pii> | <origin html> [| <owner context>]   (profile V = a view)
  alias <name> | <canonical table> | <where used html>   name used elsewhere; gets its own tbl-<name> anchor
  d <html>                     table description
  c <name> | <type> | <N|Y> | <default> | <notes html>
  pk|uq|ck|ix|tr <code> [-- <html>]
  fk <cols> -> <table>(<cols>) [action] [-- <html>]
  n <html>                     note on the current table
Inline in html fields: [[table]] links a table spec; {{text}} renders escaped code.
"""

from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

SRC = Path(__file__).parent
OUT_DIR = SRC.parent
FIRST_PART, LAST_PART = 3, 19
OWNER = {
    "s3-2": "platform", "s3-3": "identity", "s3-4": "org", "s3-5": "patients", "s3-6": "scheduling",
    "s3-7": "channels", "s3-8": "assistant", "s3-9": "knowledge", "s3-10": "care", "s3-11": "engagement",
    "s3-12": "payments", "s3-13": "estimates", "s3-14": "integration", "s3-15": "compliance",
    "s3-16": "analytics", "s3-17": "shared",
}
CONTEXTS = set(OWNER.values())
ESC = lambda s: html.escape(s, quote=False)  # noqa: E731

TABLES: dict[str, str] = {}
ALIASES: dict[str, str] = {}
ERRORS: list[str] = []


def inline(s: str, where: str) -> str:
    def code(m: re.Match[str]) -> str:
        return f"<code>{ESC(m.group(1))}</code>"

    def link(m: re.Match[str]) -> str:
        name = m.group(1)
        if name not in TABLES and name not in ALIASES:
            ERRORS.append(f"{where}: unknown table link [[{name}]]")
        return f'<a href="#tbl-{name}"><code>{name}</code></a>'

    s = re.sub(r"\{\{(.+?)\}\}", code, s)
    s = re.sub(r"\[\[([a-z0-9_]+)\]\]", link, s)
    return re.sub(XREF, xref, s)


BACKLOG = "SlotSense-AI-Phase-2-Product-Backlog.html"
HLD = "SlotSense-AI-Phase-2-HLD.html"
# Story IDs (with an optional -ACn), NFR IDs and ADR IDs outside <code> and outside existing links.
XREF = re.compile(
    r"(<code>.*?</code>|<a\b.*?</a>)"
    r"|\b((?:E\d{2}|P\d)-S\d{2})((?:-AC\d+)?)\b"
    r"|\b(NFR-[A-Z0-9]+-\d+)\b"
    r"|\b(ADR-2\d\d)\b"
)


def xref(m: re.Match[str]) -> str:
    if m.group(1):
        return m.group(1)
    if m.group(2):
        return f'<a href="{BACKLOG}#{m.group(2)}">{m.group(2)}{m.group(3)}</a>'
    if m.group(4):
        return f'<a href="{BACKLOG}#{m.group(4)}">{m.group(4)}</a>'
    return f'<a href="{HLD}#{m.group(5)}">{m.group(5)}</a>'


def split_note(rest: str) -> tuple[str, str]:
    if " -- " in rest:
        a, b = rest.split(" -- ", 1)
        return a.strip(), b.strip()
    return rest.strip(), ""


class Renderer:
    def __init__(self) -> None:
        self.out: list[str] = []
        self.ul: list[str] = []
        self.table: dict | None = None
        self.ctx: str = ""
        self.per_ctx: dict[str, list[str]] = {}
        self.owners: dict[str, list[str]] = {}
        self.schemas: dict[str, str] = {}
        self.parts: dict[int, list[str]] = {}
        self.aliases: list[tuple[str, str, str]] = []

    def flush_ul(self) -> None:
        if self.ul:
            self.out.append("<ul>\n" + "\n".join(f"  <li>{x}</li>" for x in self.ul) + "\n</ul>")
            self.ul = []

    def flush_table(self) -> None:
        t = self.table
        if not t:
            return
        self.table = None
        name, schema, prof, rls, ret, pii, origin, owner = t["head"]
        where = f"table {name}"
        o = [f'<h4 id="tbl-{name}"><code>{schema}.{name}</code></h4>']
        for d in t["desc"]:
            o.append(f"<p>{inline(d, where)}</p>")
        o.append(
            f'<p><b>Profile</b> <a href="#s1-10">{ESC(prof)}</a> &middot; <b>RLS</b> <a href="#s2-5">{ESC(rls)}</a>'
            f' &middot; <b>Retention</b> <a href="#s5-1">{ESC(ret)}</a> &middot; <b>PII</b> {ESC(pii)}'
            f" &middot; <b>Owner context</b> <code>{ESC(owner)}</code>"
            f" &middot; <b>Origin</b> {inline(origin, where)}</p>"
        )
        if t["cols"]:
            implied = "" if prof in ("X", "V") else f"; the standard profile {ESC(prof)} columns are not repeated"
            rows = []
            for c in t["cols"]:
                c = (c + ["", "", "", ""])[:5]
                nm, ty, nl, df, nt = c
                nl_txt = {"N": "not null", "Y": "null"}.get(nl, ESC(nl))
                df_txt = f"<code>{ESC(df)}</code>" if df else ""
                rows.append(
                    f"<tr><td><code>{ESC(nm)}</code></td><td><code>{ESC(ty)}</code></td><td>{nl_txt}</td>"
                    f"<td>{df_txt}</td><td>{inline(nt, where)}</td></tr>"
                )
            o.append(
                f'<div class="table-wrap"><table class="data"><caption>Columns of <code>{schema}.{name}</code>{implied}</caption>'
                '<thead><tr><th scope="col">Column</th><th scope="col">Type</th><th scope="col">Null</th>'
                '<th scope="col">Default</th><th scope="col">Notes</th></tr></thead><tbody>'
                + "".join(rows)
                + "</tbody></table></div>"
            )
        items = []
        if not any(k == "pk" for k, _ in t["keys"]):
            if prof in ("M", "A"):
                items.append(
                    f"<b>Primary key:</b> <code>pk_{name} (id)</code>; composite target "
                    f"<code>uq_{name}_tenant_id_id (tenant_id, id)</code>"
                )
            elif prof in ("P", "PA"):
                items.append(f"<b>Primary key:</b> <code>pk_{name} (id)</code>")
            elif prof == "V":
                items.append(
                    "<b>View:</b> created <code>WITH (security_invoker = true)</code>; it has no key, index or policy of "
                    "its own, so every base table's RLS policy applies to the reading role"
                )
            else:
                ERRORS.append(f"{where}: profile X needs an explicit pk line")
        labels = {"pk": "Primary key", "uq": "Unique", "ck": "Check", "ex": "Exclusion", "ix": "Index", "tr": "Trigger", "fk": "Foreign key"}
        for k, v in t["keys"]:
            if k == "n":
                items.append(f"<b>Note:</b> {inline(v, where)}")
                continue
            body, note = split_note(v)
            if k == "fk":
                m = re.match(r"^(.+?)\s*->\s*([a-z_]+\.)?([a-z0-9_]+)\s*\(([^)]*)\)\s*(.*)$", body)
                if not m:
                    ERRORS.append(f"{where}: bad fk line {v!r}")
                    continue
                cols, sch, tgt, tcols, action = m.groups()
                if tgt not in TABLES and tgt not in ALIASES:
                    ERRORS.append(f"{where}: fk to unknown table {tgt}")
                act = f" ON DELETE {ESC(action.upper())}" if action else ""
                txt = (
                    f"<code>({ESC(cols.strip())})</code> &rarr; "
                    f'<a href="#tbl-{tgt}"><code>{(sch or "")}{tgt}</code></a> <code>({ESC(tcols)})</code>{act}'
                )
            else:
                txt = f"<code>{ESC(body)}</code>"
            if note:
                txt += f" &mdash; {inline(note, where)}"
            items.append(f"<b>{labels[k]}:</b> {txt}")
        if items:
            o.append("<ul>\n" + "\n".join(f"  <li>{x}</li>" for x in items) + "\n</ul>")
        self.out.append("\n".join(o))

    def run(self, lines: list[tuple[str, int, str]]) -> None:
        i = 0
        while i < len(lines):
            fname, ln, raw = lines[i]
            where = f"{fname}:{ln}"
            line = raw.rstrip("\n")
            i += 1
            if not line.strip() or line.startswith("#!"):
                continue
            kind, _, rest = line.partition(" ")
            if kind not in ("-",):
                self.flush_ul()
            if kind in ("c", "d", "pk", "fk", "uq", "ck", "ex", "ix", "tr", "n"):
                if not self.table:
                    ERRORS.append(f"{where}: {kind} outside a table")
                    continue
                if kind == "c":
                    # Split on every pipe for the first four fields, so an empty default ("| |") stays a field.
                    self.table["cols"].append([x.strip() for x in re.split(r"\s*\|\s*", rest, maxsplit=4)])
                elif kind == "d":
                    self.table["desc"].append(rest)
                else:
                    self.table["keys"].append((kind, rest))
                continue
            self.flush_table()
            if kind == "##":
                sid, _, head = rest.partition(" | ")
                self.ctx = sid.strip()
                self.per_ctx.setdefault(self.ctx, [])
                n = int(self.ctx.split("-")[1])
                self.out = self.parts.setdefault(min(LAST_PART, FIRST_PART + n - 1), [])
                self.out.append(f'<h3 id="{self.ctx}">{ESC(head.strip())}</h3>')
            elif kind == "alias":
                a, canon, used = [x.strip() for x in rest.split(" | ", 2)]
                if canon not in TABLES:
                    ERRORS.append(f"{where}: alias {a} points at unknown table {canon}")
                self.out.append(
                    f'<tr id="tbl-{a}"><td><code>{ESC(a)}</code></td><td><a href="#tbl-{canon}"><code>{canon}</code></a></td>'
                    f"<td>{inline(used, where)}</td></tr>"
                )
            elif kind == "aliases-begin":
                self.out.append(
                    f'<div class="table-wrap"><table class="data"><caption>{inline(rest, where)}</caption>'
                    '<thead><tr><th scope="col">Name used elsewhere</th><th scope="col">Table in this design</th>'
                    '<th scope="col">Where it is used, and why the names differ</th></tr></thead><tbody>'
                )
            elif kind == "aliases-end":
                self.out.append("</tbody></table></div>")
            elif kind == "p":
                self.out.append(f"<p>{inline(rest, where)}</p>")
            elif kind == "-":
                self.ul.append(inline(rest, where))
            elif kind == "callout":
                k, label, body = [x.strip() for x in rest.split(" | ", 2)]
                self.out.append(
                    f'<div class="callout {k}"><span class="label">{ESC(label)}</span><p>{inline(body, where)}</p></div>'
                )
            elif kind in ("erd", "grid", "code"):
                body = []
                while i < len(lines) and lines[i][2].rstrip("\n") != "end":
                    body.append(lines[i][2].rstrip("\n"))
                    i += 1
                i += 1
                if kind == "code":
                    self.out.append(
                        "<figure><pre><code>" + ESC("\n".join(body)) + "</code></pre>"
                        f"<figcaption>{inline(rest, where)}</figcaption></figure>"
                    )
                elif kind == "erd":
                    self.out.append(
                        '<figure><pre class="diagram">' + ESC("\n".join(body)) + "</pre>"
                        f"<figcaption>{inline(rest, where)}</figcaption></figure>"
                    )
                else:
                    rows = [[c.strip() for c in r.strip().strip("|").split("|")] for r in body if r.strip()]
                    head = "".join(f'<th scope="col">{inline(c, where)}</th>' for c in rows[0])
                    trs = "".join(
                        "<tr>" + "".join(f"<td>{inline(c, where)}</td>" for c in r) + "</tr>" for r in rows[1:]
                    )
                    self.out.append(
                        f'<div class="table-wrap"><table class="data"><caption>{inline(rest, where)}</caption>'
                        f"<thead><tr>{head}</tr></thead><tbody>{trs}</tbody></table></div>"
                    )
            elif kind == "T":
                parts = [x.strip() for x in rest.split(" | ")]
                if len(parts) == 7:
                    parts.append(OWNER.get(self.ctx, ""))
                if len(parts) != 8 or parts[7] not in CONTEXTS:
                    ERRORS.append(f"{where}: T needs 7 fields plus an optional known owner context")
                    continue
                self.table = {"head": parts, "desc": [], "cols": [], "keys": []}
                self.per_ctx[self.ctx].append(f"{parts[1]}.{parts[0]}")
                self.owners.setdefault(parts[7], []).append(parts[0])
                self.schemas[parts[0]] = parts[1]
            else:
                ERRORS.append(f"{where}: unknown line kind {kind!r}")
        self.flush_ul()
        self.flush_table()


def main() -> int:
    files = sorted(SRC.glob("ctx-*.txt"))
    lines: list[tuple[str, int, str]] = []
    for f in files:
        for n, raw in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            lines.append((f.name, n, raw))
    for fname, n, raw in lines:
        if raw.startswith("T "):
            name = raw[2:].split(" | ")[0].strip()
            if name in TABLES:
                ERRORS.append(f"{fname}:{n}: duplicate table {name}")
            TABLES[name] = f"{fname}:{n}"
        elif raw.startswith("alias "):
            name = raw[6:].split(" | ")[0].strip()
            if name in ALIASES:
                ERRORS.append(f"{fname}:{n}: duplicate alias {name}")
            ALIASES[name] = f"{fname}:{n}"
    for a in ALIASES:
        if a in TABLES:
            ERRORS.append(f"alias {a} is also a table name")
    head = (SRC / "s3-head.html").read_text(encoding="utf-8")
    r = Renderer()
    r.run(lines)
    if ERRORS:
        print("\n".join(ERRORS))
        return 1
    nums = sorted(r.parts)
    for i, num in enumerate(nums):
        body = "\n".join(r.parts[num])
        if i == 0:
            body = head + "\n" + body
        if i == len(nums) - 1:
            body += "\n</section>"
        out = OUT_DIR / f"part-{num:02d}.html"
        out.write_text(body + "\n", encoding="utf-8")
        print(f"wrote {out.name}: {out.stat().st_size} bytes")
    (SRC / "tables.json").write_text(
        json.dumps({"by_owner": r.owners, "by_section": r.per_ctx, "schema": r.schemas, "aliases": sorted(ALIASES)}, indent=1),
        encoding="utf-8",
    )
    print(f"{len(TABLES)} tables, {len(ALIASES)} aliases")
    for k, v in r.owners.items():
        print(k, len(v))
    return 0


if __name__ == "__main__":
    sys.exit(main())
