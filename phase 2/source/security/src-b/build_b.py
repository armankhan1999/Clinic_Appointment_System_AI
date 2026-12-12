"""Build agent B's security-architecture fragments (sections 6-14) and check the whole document.

Usage: python build_b.py            expand src-b sources into ../part-20.html onward, then check
       python build_b.py --check    check only

Tokens in the sources:
  [[CTL-07]] [[TH-12]] [[RR-03]] [[Q-SEC-04]] [[OI-02]]  -> in-document link (validated)
  {{E07}} {{E07-S01}} {{P3}} {{NFR-SEC-6}}                -> backlog link (validated against the backlog JSON)
  {{ADR-213}}                                             -> HLD link (fixed list ADR-201..ADR-229)
  !!NV!!                                                  -> Not verified pill
"""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE.parent
SOURCE = OUT.parent
BACKLOG_FILE = "SlotSense-AI-Phase-2-Product-Backlog.html"
HLD_FILE = "SlotSense-AI-Phase-2-HLD.html"
NV = '<span class="pill unverified">Not verified</span>'
FIRST_PART = 20

ORDER = [
    "s06a.html", "s06b.html", "s07.html", "s08a.html", "s08b.html", "s09a.html", "s09b.html",
    "s10a.html", "s10b.html", "s10c.html", "s11a.html", "s11b.html", "s12a.html", "s12b.html",
    "s13a.html", "s13b.html", "s14a.html", "s14b.html",
]

LOCAL_REF = re.compile(r"\[\[((?:CTL|TH|RR|Q-SEC|OI|RT|CM)-\d+)\]\]")
DOC_REF = re.compile(r"\{\{((?:E\d{2}|P\d)(?:-S\d{2})?|NFR-[A-Z0-9]+-\d+|ADR-\d{3})\}\}")


def backlog_ids() -> set[str]:
    ids: set[str] = set()
    for part in "abc":
        data = json.loads((SOURCE / "backlog" / f"part-{part}.json").read_text(encoding="utf-8"))
        ids |= {n["id"] for n in data.get("nfrs", [])}
        for epic in data["epics"]:
            ids.add(epic["id"])
            ids |= {s["id"] for s in epic["stories"]}
    return ids


def control_ids() -> set[str]:
    return {c["id"] for c in json.loads((OUT / "controls.json").read_text(encoding="utf-8"))}


def agent_a_ids() -> tuple[set[str], str]:
    """Ids defined in agent A's parts (01-19); falls back to agent A's threat data while those parts are missing."""
    ids: set[str] = set()
    parts = [p for p in OUT.glob("part-*.html") if int(p.stem.split("-")[1]) < FIRST_PART]
    for p in parts:
        ids |= set(re.findall(r'\bid="([^"]+)"', p.read_text(encoding="utf-8")))
    if any(i.startswith("TH-") for i in ids):
        return ids, f"agent A parts ({len(parts)})"
    data = (OUT / "src-a" / "threats_data.py").read_text(encoding="utf-8")
    return ids | set(re.findall(r'\("(TH-\d{2,3})"', data)), "agent A threat data (parts not written yet)"


def expand(text: str, known_local: set[str], errors: list[str], doc_ids: set[str]) -> str:
    def local(m: re.Match[str]) -> str:
        rid = m.group(1)
        if rid not in known_local:
            errors.append(f"unknown local id {rid}")
        return f'<a href="#{rid}">{rid}</a>'

    def doc(m: re.Match[str]) -> str:
        rid = m.group(1)
        if rid.startswith("ADR-"):
            if not 201 <= int(rid[4:]) <= 232:
                errors.append(f"unknown ADR {rid}")
            return f'<a href="{HLD_FILE}#{rid}">{rid}</a>'
        if rid not in doc_ids:
            errors.append(f"unknown backlog id {rid}")
        return f'<a href="{BACKLOG_FILE}#{rid}">{rid}</a>'

    return DOC_REF.sub(doc, LOCAL_REF.sub(local, text)).replace("!!NV!!", NV)


VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Checker(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, int]] = []
        self.ids: dict[str, int] = {}
        self.dupes: list[str] = []
        self.links: list[tuple[str, int]] = []
        self.errors: list[str] = []
        self.headings: list[tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        line = self.getpos()[0]
        a = dict(attrs)
        if a.get("id"):
            if a["id"] in self.ids:
                self.dupes.append(f"{a['id']} (lines {self.ids[a['id']]} and {line})")
            else:
                self.ids[a["id"] or ""] = line
        if tag == "a" and a.get("href"):
            self.links.append((a["href"] or "", line))
        if tag in {"h1", "h2", "h3", "h4"}:
            self.headings.append((int(tag[1]), a.get("id") or ""))
        if tag == "th" and a.get("scope") is None and self.stack and any(t == "thead" for t, _ in self.stack):
            self.errors.append(f"line {line}: <th> in thead without scope")
        if tag not in VOID:
            self.stack.append((tag, line))

    def handle_endtag(self, tag: str) -> None:
        line = self.getpos()[0]
        if tag in VOID:
            return
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()
        else:
            self.errors.append(f"line {line}: </{tag}> does not match open {self.stack[-1] if self.stack else None}")


def check(own_parts: list[Path]) -> int:
    all_parts = sorted(OUT.glob("part-*.html"), key=lambda p: int(p.stem.split("-")[1]))
    text = "\n".join(p.read_text(encoding="utf-8") for p in all_parts)
    c = Checker()
    c.feed(text)
    c.close()
    problems = list(c.errors[:30])
    if c.stack:
        problems.append(f"unclosed tags: {c.stack[:10]}")
    if c.dupes:
        problems.append(f"duplicate ids ({len(c.dupes)}): {c.dupes[:20]}")
    backlog_html = SOURCE.parent / BACKLOG_FILE  # the published page in phase 2/ (build_all.py renders it first)
    backlog_anchor_ids = set(re.findall(r'\bid="([^"]+)"', backlog_html.read_text(encoding="utf-8")))
    missing_local, missing_backlog, missing_hld, hld_links = [], [], [], 0
    hld_ids: set[str] = set()
    for hp in (SOURCE / "hld").glob("part-*.html"):
        hld_ids |= set(re.findall(r'\bid="([^"]+)"', hp.read_text(encoding="utf-8")))
    for href, line in c.links:
        if href.startswith(("http://", "https://", "mailto:")):
            continue
        target, _, frag = href.partition("#")
        if not target:
            if frag not in c.ids:
                missing_local.append(f"#{frag} (line {line})")
        elif target == BACKLOG_FILE:
            if frag not in backlog_anchor_ids:
                missing_backlog.append(frag)
        elif target == HLD_FILE:
            hld_links += 1
            if frag not in hld_ids:
                missing_hld.append(frag)
        else:
            problems.append(f"link to unexpected file {href}")
    if missing_local:
        problems.append(f"unresolved in-document links ({len(missing_local)}): {missing_local[:30]}")
    if missing_hld:
        problems.append(f"unresolved HLD anchors ({len(missing_hld)}): {sorted(set(missing_hld))}")
    if missing_backlog:
        problems.append(f"unresolved backlog anchors ({len(missing_backlog)}): {sorted(set(missing_backlog))[:30]}")
    # Heading order inside agent B's parts: h2 then h3, no skipped levels.
    own = Checker()
    own.feed("\n".join(p.read_text(encoding="utf-8") for p in own_parts))
    last = 1
    for level, hid in own.headings:
        if level > last + 1:
            problems.append(f"heading level jumps to h{level} at {hid}")
        last = level
    print(f"checked {len(all_parts)} parts ({len(own_parts)} by agent B): {len(c.ids)} ids, {len(c.links)} links, "
          f"{hld_links} HLD links checked against hld/part-*.html")
    for p in problems:
        print("  -", p)
    print("RESULT:", "OK" if not problems else "FAIL")
    return 1 if problems else 0


OWNER_BY_AREA = {
    "s4-1": "Platform engineering lead", "s4-2": "Backend lead (identity)", "s4-3": "Backend lead (patients and identity)",
    "s4-4": "Backend lead (tenancy)", "s4-5": "Backend lead (owning context)", "s4-6": "Backend lead (channels)",
    "s4-7": "AI engineering lead", "s4-8": "Backend lead (channels)", "s4-9": "Backend lead (integration)",
    "s4-10": "Backend lead (payments)", "s4-11": "Backend lead (care and knowledge)",
    "s4-12": "Platform engineering lead", "s4-13": "Platform engineering lead", "s4-14": "Security lead",
    "s4-15": "Compliance product owner",
}
OWNER_OVERRIDE = {"TH-07": "Security lead", "TH-12": "Security lead", "TH-42": "Backend lead (channels)",
                  "TH-91": "Security lead", "TH-60": "Backend lead (channels)", "TH-99": "AI engineering lead"}
GAP_TEXT = {
    "CTL-10_retired": "Step-up within 5 minutes is in the backlog only for signing prescriptions ({{E15-S02}}) and approving "
              "controlled documents ({{E21-S02}}). Data exports, role and scope changes, connector, gateway and channel "
              "binding changes, refund approvals outside the tenant's rule, bulk messaging, executing an erasure and "
              "operator grants have no story.",
}
NEEDED_BY = {"CTL-10": "R1"}
# Gaps closed by stories the coordinator added to the backlog on 12 Dec 2026.
CLOSED_BY = {"CTL-10": "P3-S09", "CTL-21": "P7-S10", "CTL-73": "P7-S11"}
TH_TO_RR = {"TH-07": "RR-06", "TH-12": "RR-18", "TH-42": "RR-18", "TH-52": "RR-10", "TH-57": "RR-16",
            "TH-60": "RR-12", "TH-78": "RR-01", "TH-91": "RR-18", "TH-99": "RR-03, RR-08, RR-09"}


def agent_a_rows(kind: str) -> list[tuple[str, str, list[str]]]:
    """Rows (id, area, plain cells) of agent A's threat ('TH') or control ('CTL') tables."""
    rows = []
    for p in sorted(OUT.glob("part-*.html"), key=lambda q: int(q.stem.split("-")[1])):
        if int(p.stem.split("-")[1]) >= FIRST_PART:
            continue
        area = ""
        for m in re.finditer(rf'<h3 id="(s[45]-\d+)"|<tr id="({kind}-\d+)">(.*?)</tr>', p.read_text(encoding="utf-8"), re.S):
            if m.group(1):
                area = m.group(1)
                continue
            cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "; ", c))).strip()
                     for c in re.findall(r"<td[^>]*>(.*?)</td>", m.group(3), re.S)]
            rows.append((m.group(2), area, cells))
    return rows


def residual_table(errors: list[str]) -> str:
    rows = agent_a_rows("TH")
    if not rows:
        return '<p>!!NV!! Section 4 was not available when this part was built.</p>'
    out = []
    for tid, area, cells in rows:
        m = re.search(r"(\d)\s*×\s*(\d)\s*=\s*(\d+)\s*(\w+)", cells[7].replace("&times;", "×"))
        if not m or int(m.group(3)) < 9:
            continue
        rr = TH_TO_RR.get(tid)
        if rr is None:
            errors.append(f"residual >= 9 threat {tid} has no RR mapping")
            rr = ""
        summary = cells[2] if len(cells[2]) <= 170 else cells[2][:167].rsplit(" ", 1)[0] + " ..."
        ctls = ", ".join(f"[[{c}]]" for c in dict.fromkeys(re.findall(r"CTL-\d+", cells[6])))
        rrs = ", ".join(f"[[{r.strip()}]]" for r in rr.split(",") if r.strip())
        out.append(f'<tr><td class="id">[[{tid}]]</td><td>{summary}</td><td>{m.group(1)}&times;{m.group(2)} = '
                   f'{m.group(3)} {m.group(4)}</td><td>{ctls}</td><td>{OWNER_OVERRIDE.get(tid, OWNER_BY_AREA.get(area, "Security lead"))}</td>'
                   f"<td>{rrs}</td></tr>")
    return ('<div class="table-wrap"><table class="data"><caption>Threats with a residual score of 9 or more '
            "(generated from section 4)</caption>\n<thead><tr><th scope=\"col\">Threat</th><th scope=\"col\">Summary</th>"
            '<th scope="col">Residual</th><th scope="col">Controls</th><th scope="col">Owner</th>'
            '<th scope="col">Tracked in</th></tr></thead>\n<tbody>\n' + "\n".join(out) + "\n</tbody></table></div>")


def gaps_table() -> str:
    out = []
    for cid, _area, cells in agent_a_rows("CTL"):
        joined = " ".join(cells)
        if "none yet" not in cells[6].lower() and "gap, section 14" not in joined.lower():
            continue
        if cid in CLOSED_BY:
            continue
        what = GAP_TEXT.get(cid, "No backlog story builds this control yet.")
        out.append(f'<tr><td class="id">[[{cid}]]</td><td>{cells[1]}</td><td>{what}</td><td>{cells[6]}</td>'
                   f'<td>{NEEDED_BY.get(cid, "R0")}</td></tr>')
    if not out:
        return "<p>No control in section 5 is without a building story at the time of this build.</p>"
    return ('<div class="table-wrap"><table class="data"><caption>Controls without a story (generated from section 5)'
            '</caption>\n<thead><tr><th scope="col">Control</th><th scope="col">Name</th><th scope="col">Gap</th>'
            '<th scope="col">Built by today</th><th scope="col">Needed by</th></tr></thead>\n<tbody>\n' + "\n".join(out) + "\n</tbody></table></div>")


def build() -> list[Path]:
    doc_ids = backlog_ids()
    ctl = control_ids()
    a_ids, a_source = agent_a_ids()
    sources = [(name, (HERE / name).read_text(encoding="utf-8")) for name in ORDER if (HERE / name).exists()]
    auto_errors: list[str] = []
    sources = [(name, body.replace("<!--AUTO:RESIDUAL-->", residual_table(auto_errors))
                .replace("<!--AUTO:GAPS-->", gaps_table())) for name, body in sources]
    own_local = set()
    for _, body in sources:
        own_local |= set(re.findall(r'\bid="((?:RR|Q-SEC|OI|RT|CM)-\d+)"', body))
    known = ctl | {i for i in a_ids if i.startswith("TH-")} | own_local
    errors: list[str] = list(auto_errors)
    for old in OUT.glob("part-*.html"):
        if int(old.stem.split("-")[1]) >= FIRST_PART:
            old.unlink()
    written = []
    for n, (name, body) in enumerate(sources, start=FIRST_PART):
        path = OUT / f"part-{n:02d}.html"
        path.write_text(expand(body, known, errors, doc_ids).strip() + "\n", encoding="utf-8")
        written.append(path)
    cited_ctl = set()
    cited_th = set()
    for _, body in sources:
        cited_ctl |= set(re.findall(r"\[\[(CTL-\d+)\]\]", body))
        cited_th |= set(re.findall(r"\[\[(TH-\d+)\]\]", body))
    print(f"threat ids from {a_source}; controls.json has {len(ctl)} controls")
    print(f"wrote {len(written)} parts: part-{FIRST_PART:02d} .. part-{FIRST_PART + len(written) - 1:02d} "
          f"from {[s[0] for s in sources]}")
    print(f"controls cited: {len(cited_ctl)} of {len(ctl)}; not cited: {sorted(ctl - cited_ctl)}")
    print(f"threats cited: {len(cited_th)}")
    if errors:
        print("EXPANSION ERRORS:", sorted(set(errors)))
    return written


def main() -> int:
    if "--check" in sys.argv:
        own = [p for p in OUT.glob("part-*.html") if int(p.stem.split("-")[1]) >= FIRST_PART]
        return check(sorted(own))
    written = build()
    return check(written)


if __name__ == "__main__":
    sys.exit(main())
