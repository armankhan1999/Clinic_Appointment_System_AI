"""Build agent A's security fragments (s1-s5) into ../part-01.html .. ../part-19.html.

Parts 01-10 come from hand-written sources in hand/ (s1-s3). Parts 11-19 are generated from threats_data,
controls_data and trace_data (s4, s5). Also rewrites ../controls.json. Run: python gen.py
"""

from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from common import STORY_IDS, NFR_IDS, band, expand, risk_cell
from controls_data import C, GROUPS
from threats_data import AREAS, T
from trace_data import NFRS, STORIES
import write_controls_json

HERE = Path(__file__).parent
HAND = HERE / "hand"
OUT = HERE.parent

TYPE_WORDS = {"P": "Preventive", "D": "Detective", "C": "Corrective"}
THREAT_PARTS = {11: ["edge", "staff", "patient"], 12: ["tenant", "api"], 13: ["channel", "ai"],
                14: ["voice", "integ", "pay"], 15: ["files", "data", "supply", "insider", "privacy"]}
CONTROL_PARTS = {16: ["net", "idn", "authz"], 17: ["api", "ext"], 18: ["data", "ai", "files"],
                 19: ["log", "sdlc", "ops"]}
TB_COUNT = 14


def tid_key(t: tuple) -> int:
    return int(t[0].split("-")[1])


def known_ids() -> set[str]:
    ids = {t[0] for t in T} | {c[0] for c in C}
    ids |= {f"TB-{n:02d}" for n in range(1, TB_COUNT + 1)}
    return ids


def links(ids: list[str]) -> str:
    return ", ".join(f"[[{i}]]" for i in ids)


def docrefs(ids: list[str]) -> str:
    return ", ".join(f"{{{{{i}}}}}" for i in ids)


def threat_table(area: str) -> str:
    _key, hid, title, intro = next(a for a in AREAS if a[0] == area)
    rows = []
    for tid, ar, cat, text, li, im, ctls, rl, ri, eps in sorted((t for t in T if t[1] == area), key=tid_key):
        rows.append(
            f'<tr id="{tid}"><td class="id">{tid}</td><td>{cat}</td><td>{text}</td><td>{li}</td><td>{im}</td>'
            f"<td>{risk_cell(li, im)}</td><td>{links(ctls)}</td><td>{risk_cell(rl, ri)}</td><td>{docrefs(eps)}</td></tr>"
        )
    name = title.split(" ", 1)[1]
    return (
        f'<h3 id="{hid}">{title}</h3>\n<p>{intro}</p>\n'
        f'<div class="table-wrap"><table class="data"><caption>Threats: {name.lower()}</caption>\n'
        '<thead><tr><th scope="col">ID</th><th scope="col">STRIDE / LINDDUN</th><th scope="col">Threat (attacker and path)</th>'
        '<th scope="col">L</th><th scope="col">I</th><th scope="col">Inherent</th><th scope="col">Controls</th>'
        '<th scope="col">Residual</th><th scope="col">Epic</th></tr></thead>\n<tbody>\n'
        + "\n".join(rows)
        + "\n</tbody></table></div>\n"
    )


def mitigates() -> dict[str, list[str]]:
    m: dict[str, list[str]] = defaultdict(list)
    for t in sorted(T, key=tid_key):
        for c in t[6]:
            m[c].append(t[0])
    return m


def built_cell(cid: str, epics: list[str]) -> str:
    cell = docrefs(epics)
    stories = STORIES.get(cid, [])
    if stories:
        cell += "<br>Stories: " + docrefs(stories)
    else:
        cell += "<br>Stories: none yet (gap, section 14)"
    nfrs = NFRS.get(cid, [])
    if nfrs:
        cell += "<br>NFR: " + docrefs(nfrs)
    return cell


def control_table(group: str, mit: dict[str, list[str]]) -> str:
    _key, hid, title = next(g for g in GROUPS if g[0] == group)
    rows = []
    for cid, gr, name, what, typ, where, test, built in C:
        if gr != group:
            continue
        types = ", ".join(TYPE_WORDS[x.strip()] for x in typ.split(","))
        threats = links(mit.get(cid, [])) or "Compliance duty (section 10)"
        rows.append(
            f'<tr id="{cid}"><td class="id">{cid}</td><td><strong>{name}</strong></td><td>{what}</td><td>{types}</td>'
            f"<td>{where}</td><td>{test}</td><td>{built_cell(cid, built)}</td><td>{threats}</td></tr>"
        )
    name = title.split(" ", 1)[1]
    return (
        f'<h3 id="{hid}">{title}</h3>\n'
        f'<div class="table-wrap"><table class="data"><caption>Controls: {name.lower()}</caption>\n'
        '<thead><tr><th scope="col">ID</th><th scope="col">Control</th><th scope="col">What it does</th>'
        '<th scope="col">Type</th><th scope="col">Enforced at</th><th scope="col">How it is tested</th>'
        '<th scope="col">Built by</th><th scope="col">Mitigates</th></tr></thead>\n<tbody>\n'
        + "\n".join(rows)
        + "\n</tbody></table></div>\n"
    )


def s4_open() -> str:
    inh = Counter(band(t[4] * t[5])[0] for t in T)
    res = Counter(band(t[7] * t[8])[0] for t in T)
    order = ["Critical", "High", "Medium", "Low"]
    kpis = "".join(
        f'<div class="kpi"><b>{inh[b]} &rarr; {res[b]}</b><span>{b}: inherent &rarr; residual</span></div>' for b in order
    )
    area_rows = []
    for key, hid, title, _ in AREAS:
        ts = [t for t in T if t[1] == key]
        ri = Counter(band(t[4] * t[5])[0] for t in ts)
        rr = Counter(band(t[7] * t[8])[0] for t in ts)
        top = max(ts, key=lambda t: (t[7] * t[8], t[8], -tid_key(t)))
        area_rows.append(
            f'<tr><td><a href="#{hid}">{title}</a></td><td>{len(ts)}</td>'
            f"<td>{ri['Critical']} / {ri['High']} / {ri['Medium']} / {ri['Low']}</td>"
            f"<td>{rr['Critical']} / {rr['High']} / {rr['Medium']} / {rr['Low']}</td>"
            f"<td>[[{top[0]}]] ({top[7] * top[8]})</td></tr>"
        )
    high = sorted((t for t in T if t[7] * t[8] >= 9), key=lambda t: (-(t[7] * t[8]), -t[8], tid_key(t)))
    high_rows = []
    for t in high:
        plain = re.sub(r"<[^>]+>", "", t[3])
        first = plain.split(". ")[0].split(": ")[0]
        short = first if len(first) <= 150 else first[:147].rsplit(" ", 1)[0] + "&hellip;"
        high_rows.append(
            f"<tr><td>[[{t[0]}]]</td><td>{short}</td><td>{risk_cell(t[7], t[8])}</td><td>{links(t[6])}</td></tr>"
        )
    return (
        '<section id="s4" aria-labelledby="s4-h">\n<h2 id="s4-h">4. Threat catalogue: '
        f"{len(T)} threats, rated before and after controls</h2>\n"
        f'<p class="section-sub">{len(T)} threats in {len(AREAS)} areas. Each row names a concrete attacker and path, rates '
        "likelihood (L) and impact (I) before controls, lists the controls that answer it, and rates what is left once "
        "those controls are built and tested (method in 1.3).</p>\n"
        f'<div class="kpis">{kpis}</div>\n'
        "<p>Read the residual column as a target, not a fact: it holds only when the listed controls are built, tested "
        'and evidenced. Ids are stable and append-only, so the threats added in this revision (TH-100 onward) sit in '
        "their area tables out of numeric order.</p>\n"
        '<div class="table-wrap"><table class="data"><caption>Threats by area: counts by band '
        "(Critical / High / Medium / Low)</caption>\n"
        '<thead><tr><th scope="col">Area</th><th scope="col">Threats</th><th scope="col">Inherent</th>'
        '<th scope="col">Residual</th><th scope="col">Highest residual</th></tr></thead>\n<tbody>\n'
        + "\n".join(area_rows)
        + "\n</tbody></table></div>\n"
        '<div class="callout risk"><span class="label">Residual score of 9 or more</span>'
        f"<p>These {len(high)} threats keep a residual score of 9 or more (the top of the Medium band and above) even with every listed control in place. "
        'Section 14 (<a href="#s14">residual risks</a>) carries them with owners.</p></div>\n'
        '<div class="table-wrap"><table class="data"><caption>Highest residual threats</caption>\n'
        '<thead><tr><th scope="col">Threat</th><th scope="col">Summary</th><th scope="col">Residual</th>'
        '<th scope="col">Controls</th></tr></thead>\n<tbody>\n'
        + "\n".join(high_rows)
        + "\n</tbody></table></div>\n"
    )


def s5_open(mit: dict[str, list[str]]) -> str:
    types: Counter[str] = Counter()
    where: Counter[str] = Counter()
    for c in C:
        for x in c[4].split(","):
            types[TYPE_WORDS[x.strip()]] += 1
        for w in c[5].split(","):
            word = w.strip().split(" ")[0]
            where[word if word.isupper() else word.capitalize()] += 1
    kp = "".join(f'<div class="kpi"><b>{n}</b><span>{k}</span></div>' for k, n in types.most_common())
    wh = ", ".join(f"{k} {n}" for k, n in sorted(where.items(), key=lambda kv: (-kv[1], kv[0])))
    gaps = [c[0] for c in C if not STORIES.get(c[0])]
    unused = [c[0] for c in C if not mit.get(c[0])]
    return (
        '<section id="s5" aria-labelledby="s5-h">\n<h2 id="s5-h">5. Control catalogue: '
        f"{len(C)} controls, each with a test and an owning epic</h2>\n"
        f'<p class="section-sub">{len(C)} controls. Each states what it does, whether it prevents, detects or corrects, '
        "where it is enforced, how we test it, which epic and stories build it, and which threats it answers. Controls "
        "that extend Phase 1 cite the file and line they build on.</p>\n"
        f'<div class="kpis"><div class="kpi"><b>{len(C)}</b><span>Controls</span></div>{kp}</div>\n'
        f"<p>Enforcement points, counting a control once per layer it touches: {wh}. The same ids are published in "
        "<code>controls.json</code> for the other Phase 2 documents. Values marked Proposed are starting points that the "
        "owning epic confirms with the product owner. Where this table and the backlog's acceptance criteria differ, the "
        "backlog wins and this table has been aligned to it.</p>\n"
        '<div class="callout rule"><span class="label">Rule</span><p>A control counts only when its test runs in CI or '
        "on a schedule and its evidence is kept (section 13). A control that exists only in a document is a gap.</p></div>\n"
        + (
            f'<div class="callout warn"><span class="label">Gaps found while tracing to the backlog</span><p>No backlog '
            f"story builds {', '.join(f'[[{g}]]' for g in gaps)} yet. Each needs a story before R0 closes.</p></div>\n"
            if gaps
            else '<div class="callout rule"><span class="label">Every control has a backlog story</span><p>Tracing found '
            "three controls without one; the backlog now builds them: step-up authentication [[CTL-10]] in {{P3-S09}}, "
            "the input-validation and output-encoding standard [[CTL-21]] in {{P7-S10}}, and personnel security "
            "[[CTL-73]] in {{P7-S11}}.</p></div>\n"
        )
        + (
            f"<p>Controls not referenced by any threat (compliance duties): {', '.join(f'[[{u}]]' for u in unused)}.</p>\n"
            if unused
            else ""
        )
    )


def s5_trace() -> str:
    by_epic: dict[str, list[str]] = defaultdict(list)
    for c in C:
        for e in c[7]:
            by_epic[e].append(c[0])

    def ekey(e: str) -> tuple[int, int]:
        return (0 if e.startswith("P") else 1, int(e[1:]))

    rows = []
    for e in sorted(by_epic, key=ekey):
        threats = sorted({t[0] for t in T if e in t[9]}, key=lambda x: int(x.split("-")[1]))
        rows.append(f"<tr><td>{{{{{e}}}}}</td><td>{links(by_epic[e])}</td><td>{links(threats) or '-'}</td></tr>")
    return (
        '<h3 id="s5-12">5.12 Controls and threats by epic</h3>\n'
        "<p>Use this table when an epic starts: its Definition of Ready includes reading these threats and planning the "
        "SEC and QA tasks for these controls ([[CTL-65]]).</p>\n"
        '<div class="table-wrap"><table class="data"><caption>Controls and threats per epic</caption>\n'
        '<thead><tr><th scope="col">Epic</th><th scope="col">Controls it builds</th>'
        '<th scope="col">Threats it must answer</th></tr></thead>\n<tbody>\n'
        + "\n".join(rows)
        + "\n</tbody></table></div>\n</section>\n"
    )


def check_trace() -> list[str]:
    problems = []
    for cid, stories in STORIES.items():
        problems += [f"{cid}: unknown story {s}" for s in stories if s not in STORY_IDS]
    for cid, nfrs in NFRS.items():
        problems += [f"{cid}: unknown NFR {n}" for n in nfrs if n not in NFR_IDS]
    missing_ctl = {c[0] for c in C} - set(STORIES)
    problems += [f"{c}: no STORIES entry" for c in sorted(missing_ctl)]
    return problems


def main() -> int:
    known = known_ids()
    missing: list[str] = []
    mit = mitigates()
    parts: dict[int, str] = {}
    for src in sorted(HAND.glob("part-*.html")):
        parts[int(src.stem.split("-")[1])] = src.read_text(encoding="utf-8")
    for n, areas in THREAT_PARTS.items():
        body = "".join(threat_table(a) for a in areas)
        if n == 11:
            body = s4_open() + body
        if n == 15:
            body += "</section>\n"
        parts[n] = body
    for n, groups in CONTROL_PARTS.items():
        body = "".join(control_table(g, mit) for g in groups)
        if n == 16:
            body = s5_open(mit) + body
        if n == 19:
            body += s5_trace()
        parts[n] = body
    for n in sorted(parts):
        text = expand(parts[n], known, missing)
        (OUT / f"part-{n:02d}.html").write_text(text.strip() + "\n", encoding="utf-8")
    print(f"threats={len(T)} controls={len(C)} parts={sorted(parts)}")
    bad_ctl = sorted({c for t in T for c in t[6]} - {c[0] for c in C})
    print("threat rows citing unknown controls:", bad_ctl or "none")
    print("unknown references:", sorted(set(missing)) or "none")
    print("trace problems:", check_trace() or "none")
    tids = sorted(tid_key(t) for t in T)
    print("threat ids contiguous:", tids == list(range(1, len(T) + 1)))
    cids = [c[0] for c in C]
    print("control ids contiguous:", cids == [f"CTL-{i:02d}" for i in range(1, len(C) + 1)])
    write_controls_json.main()
    return 1 if missing or bad_ctl or check_trace() else 0


if __name__ == "__main__":
    sys.exit(main())
