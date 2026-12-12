"""Render the Phase 2 product backlog HTML from the three backlog JSON parts."""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from kit import esc, footer, inline, page

HERE = Path(__file__).parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "out" / "SlotSense-AI-Phase-2-Product-Backlog.html"

GROUPS = [
    ("g-platform", "Platform enablers", "Work every hospital depends on before and alongside the features: cloud, tenancy, identity, messaging, observability, AI operations, security assurance and the patient web app.", [f"P{i}" for i in range(1, 9)]),
    ("g-foundations", "SaaS platform foundations (F1-F5)", "What every hospital or chain needs before go-live.", ["E01", "E02", "E03", "E04", "E05"]),
    ("g-identity", "Patient identity (F6-F8)", "Family booking and the two identity checks Indian hospitals use, without ever storing an Aadhaar number.", ["E06", "E07", "E08"]),
    ("g-access", "Access and front office (F9-F14)", "How patients reach the right doctor by chat, phone or in person.", ["E09", "E10", "E11", "E12", "E13", "E14"]),
    ("g-care", "Care after the consultation (F15-F18)", "Prescriptions, reports, follow-ups and the patient's voice.", ["E15", "E16", "E17", "E18"]),
    ("g-money", "Money, knowledge and insight (F19-F22)", "Faster payments, clear costs, current SOPs and numbers leaders trust.", ["E19", "E20", "E21", "E22"]),
]
RELEASES = [
    ("R0", "Foundation", "Phase 1 runs as tenant 1 on AWS Mumbai with Supabase Mumbai, multi-tenant underneath. Users see no change."),
    ("R1", "Clinic plan GA", "First paying clinics on WhatsApp; DPDP-ready before 13 May 2027."),
    ("R2", "Hospital plan GA", "Multispecialty hospitals: departments, HIS connector, ABDM, voice, queue, care after the consultation, payments, estimates, knowledge hub."),
    ("R3", "Hospital chain plan GA", "Chains: multi-hospital administration with single sign-on, the full integration hub, chain analytics and the dedicated-database option."),
]


def load() -> tuple[list[dict], list[dict], list[dict]]:
    epics: list[dict] = []
    personas: list[dict] = []
    nfrs: list[dict] = []
    for name in ("part-a.json", "part-b.json", "part-c.json"):
        p = HERE / "backlog" / name
        if not p.exists():
            print(f"missing {p}", file=sys.stderr)
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        epics += d.get("epics", [])
        personas += d.get("personas", [])
        nfrs += d.get("nfrs", [])
    mp = HERE / "backlog" / "nfr_map.json"
    if mp.exists():
        nmap = json.loads(mp.read_text(encoding="utf-8"))
        for e in epics:
            if not e.get("nfrs") and e["id"] in nmap:
                e["nfrs"] = nmap[e["id"]]
    return epics, personas, nfrs


def pills(*items: tuple[str, str]) -> str:
    return "".join(f'<span class="pill {cls}">{inline(text)}</span>' for cls, text in items if text)


def ref(x: str, known: set[str]) -> str:
    return f'<a href="#{esc(x)}">{esc(x)}</a>' if x in known else esc(x)


def story_card(s: dict, known: set[str]) -> str:
    pr = s.get("priority", "")
    facts = pills(
        (pr.lower(), pr),
        ("", s.get("release", "")),
        ("", f"{s.get('points', '?')} pts"),
        ("", s.get("plan_gate", "")),
        ("", " ".join(s.get("layers", []))),
    )
    deps = s.get("depends_on") or []
    dep_html = f'<p class="section-sub">Depends on: {", ".join(ref(d, known) for d in deps)}</p>' if deps else ""
    acs = []
    for i, ac in enumerate(s.get("acceptance", []), 1):
        acs.append(
            f'<li id="{esc(s["id"])}-AC{i}"><div class="gwt"><span>Given</span><div>{inline(ac.get("given", ""))}</div>'
            f'<span>When</span><div>{inline(ac.get("when", ""))}</div><span>Then</span><div>{inline(ac.get("then", ""))}</div></div></li>'
        )
    notes = f'<p class="section-sub">{inline(s["notes"])}</p>' if s.get("notes") else ""
    return (
        f'<div class="card" id="{esc(s["id"])}">\n<h4>{esc(s["id"])} {inline(s.get("title", ""))}</h4>\n'
        f'<p class="story">As a {inline(s.get("as_a", ""))}, I want {inline(s.get("i_want", ""))}, so that {inline(s.get("so_that", ""))}.</p>\n'
        f'<div class="facts">{facts}</div>\n{dep_html}\n<ol class="ac">\n' + "\n".join(acs) + f"\n</ol>\n{notes}\n</div>"
    )


def bullet(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>" if items else "<p>None.</p>"


def epic_block(e: dict, known: set[str]) -> str:
    stories = e.get("stories", [])
    pts = sum(int(s.get("points", 0)) for s in stories)
    feature = f'{e["feature"]} · ' if e.get("feature") else ""
    head = (
        f'<h3 id="{esc(e["id"])}">{esc(e["id"])} {inline(e.get("title", ""))}</h3>\n'
        f'<div class="facts" style="margin-top:8px">{pills((e.get("priority", "").lower(), e.get("priority", "")), ("", e.get("release", "")), ("", f"{len(stories)} stories"), ("", f"{pts} pts"))}</div>\n'
        f'<p>{inline(e.get("goal", ""))}</p>\n'
    )
    rows = [
        ("Feature", esc(feature.rstrip(" · ")) or "Platform enabler"),
        ("Pain", inline(e.get("pain", "")) or "Enabler for every feature."),
        ("Plans", inline(e.get("plans", ""))),
        ("Metered", inline(e.get("metered", ""))),
        ("Each hospital sets", inline(e.get("tenant_settings", ""))),
        ("Depends on", ", ".join(ref(d, known) for d in e.get("depends_on", [])) or "None"),
        ("Compliance", "; ".join(inline(c) for c in e.get("compliance", [])) or "None specific"),
        ("NFRs", ", ".join(ref(n, known) for n in e.get("nfrs", [])) or "Product-wide NFRs"),
    ]
    table = '<div class="table-wrap"><table class="data"><tbody>' + "".join(
        f'<tr><th scope="row" style="width:180px">{k}</th><td>{v}</td></tr>' for k, v in rows
    ) + "</tbody></table></div>"
    scope = (
        '<div class="table-wrap"><table class="data"><thead><tr><th scope="col">In scope</th><th scope="col">Out of scope</th></tr></thead>'
        f'<tbody><tr><td>{bullet(e.get("in_scope", []))}</td><td>{bullet(e.get("out_of_scope", []))}</td></tr></tbody></table></div>'
    )
    extra = ""
    if e.get("success_metrics"):
        extra += f"<h4>Success measures</h4>{bullet(e['success_metrics'])}"
    if e.get("risks"):
        extra += f"<h4>Risks</h4>{bullet(e['risks'])}"
    stories_html = "\n".join(story_card(s, known) for s in stories)
    return f"{head}{table}{scope}{extra}\n<details open><summary>Stories and acceptance criteria for {esc(e['id'])}</summary><div>\n{stories_html}\n</div></details>"


def main() -> None:
    epics, personas, nfrs = load()
    by_id = {e["id"]: e for e in epics}
    known: set[str] = set(by_id)
    for e in epics:
        known |= {s["id"] for s in e.get("stories", [])}
    known |= {n["id"] for n in nfrs}
    all_stories = [s for e in epics for s in e.get("stories", [])]
    total_pts = sum(int(s.get("points", 0)) for s in all_stories)
    total_ac = sum(len(s.get("acceptance", [])) for s in all_stories)

    body: list[str] = []
    # 1 How to use
    body.append(f"""<section id="s1" aria-labelledby="s1-h">
<h2 id="s1-h">1. How to use this backlog</h2>
<p class="section-sub">{len(epics)} epics, {len(all_stories)} user stories, {total_ac} acceptance criteria and {total_pts} story points, all traced to the 22 approved features.</p>
<ul>
<li><b>IDs.</b> Epics <code>E01</code>-<code>E22</code> match features F1-F22 one to one (E07 is F7). Platform enablers are <code>P1</code>-<code>P8</code>. Stories are <code>E07-S01</code>, acceptance criteria <code>E07-S01-AC1</code>, tasks <code>E07-S01-T01</code> (in the <a href="SlotSense-AI-Phase-2-Task-Tracker.html">task tracker</a>), architecture decisions <code>ADR-2NN</code> (in the <a href="SlotSense-AI-Phase-2-HLD.html">HLD</a>).</li>
<li><b>Priority</b> is MoSCoW within the story's release: <span class="pill must">Must</span> blocks the release, <span class="pill should">Should</span> is expected but can slip one release with the product owner's approval, <span class="pill could">Could</span> is optional.</li>
<li><b>Points</b> use the Fibonacci scale 1, 2, 3, 5, 8, 13 for relative effort, including tests, docs and review. Anything above 13 is split before it is pulled into a sprint.</li>
<li><b>Layers</b> show which disciplines a story needs: BE backend, FE frontend, DB database, AI agent and models, INT integrations, OPS infrastructure and observability, SEC security, QA tests, DOC documentation.</li>
<li><b>Plan gate</b> names the lowest plan that includes the story. Plan checks run in the service layer and the screen hides what the plan does not include (ADR-227).</li>
<li><b>Problem codes</b> in criteria are written in lower case, for example <code>step_up_required</code>; the API sends them in upper snake case (<code>STEP_UP_REQUIRED</code>), as Phase 1 does (<code>apps/backend/src/clinic/domain/results.py</code>). The low-level design (section 11.1) lists every code with its HTTP status. Another tenant's or another branch's record returns 404; a role without the permission gets 403.</li>
<li>Every acceptance criterion is written as Given / When / Then with concrete values, so it becomes an automated test. A story is done only when all its criteria pass in CI.</li>
</ul>
<h3 id="s1-1">1.1 Definition of ready</h3>
<ul>
<li>The story names its persona, plan gate, release, priority and points, and links its epic's feature in the BRD.</li>
<li>Acceptance criteria cover the happy path, validation and negative paths, tenant isolation, audit, and external failures where an outside system is called.</li>
<li>Dependencies are done or scheduled earlier in the same sprint; API and data changes are reflected in the <a href="SlotSense-AI-Phase-2-LLD.html">LLD</a>.</li>
<li>UI stories have a design from the <code>slotsense-ui-designer</code> agent that follows the SlotSense design system, including empty, loading and error states.</li>
<li>Security-relevant stories (identity, money, personal data, AI) have their threats and controls listed in the <a href="SlotSense-AI-Phase-2-Security-Architecture.html">security architecture</a>.</li>
<li>Anything marked Not verified that the story depends on is resolved or has a spike story ahead of it.</li>
</ul>
<h3 id="s1-2">1.2 Definition of done</h3>
<ul>
<li>Every acceptance criterion has an automated test (unit, integration against a real Postgres with RLS on, or Playwright end to end) and it passes in CI.</li>
<li>The cross-tenant isolation suite passes: no query, API, job, cache key, file path or log line can reach another tenant's data.</li>
<li>Lint, format and type checks are clean for every app touched (<code>uv run ruff check</code>, <code>uv run ruff format --check</code>, <code>uv run mypy</code>, <code>uv run pytest -q</code>; <code>npm run lint</code>, <code>npx tsc --noEmit</code>, <code>npm run test</code>, <code>npm run build</code>).</li>
<li>Security checks pass: dependency audit, secret scan and static analysis with no new high or critical finding; inputs validated at every trust boundary; authorization checked on every endpoint; no secrets or personal data in logs.</li>
<li>Business-data writes and security events are audit-logged; errors return RFC 9457 problem details with stable codes; every external call has a timeout, retries with backoff and a user-facing fallback.</li>
<li>Migrations are reversible, tested up and down, and safe for existing data (expand, backfill, then contract).</li>
<li>UI meets WCAG 2.2 AA, works by keyboard, has no console errors, and was checked in a live browser at 1440x900 and 390x844, including the network panel.</li>
<li>AI changes pass the evaluation suites in CI (the 38 Phase 1 scenarios plus the feature's own suite) with no drop in faithfulness or safety scores.</li>
<li>Metering events are recorded for every billable action the story adds, and the plan gate is enforced.</li>
<li>Docs are updated (API reference, runbook, <code>.env.example</code>) and the task tracker row is marked done with the commit reference.</li>
</ul>
</section>""")

    # 2 Vision and outcomes
    body.append("""<section id="s2" aria-labelledby="s2-h">
<h2 id="s2-h">2. Product goal and how success is measured</h2>
<p class="section-sub">SlotSense AI runs the front door of multispecialty hospitals and hospital chains in India and is sold per facility on a yearly subscription.</p>
<p>Phase 2 turns the single-clinic Phase 1 system into a multi-tenant SaaS with 22 features across five groups. The design rule stays the same: AI drafts, suggests and finds answers, and people approve. Money, identity, slots, tax and clinical decisions stay with rules and clinicians.</p>
<h3 id="s2-1">2.1 Outcomes each pilot measures first</h3>
<p>Most Indian outcome figures in this market are vendor claims, so each pilot hospital records its own baseline before features are switched on, then the same measures after go-live.</p>
<div class="table-wrap"><table class="data"><thead><tr><th scope="col">Measure</th><th scope="col">Definition</th><th scope="col">Epics</th></tr></thead><tbody>
<tr><td>No-show rate</td><td>Booked appointments marked no-show divided by booked appointments, per branch and month</td><td><a href="#E14">E14</a></td></tr>
<tr><td>NABH KPI 22, OPD waiting time</td><td>Scheduled time (or arrival for walk-ins) to consultant start, every patient, monthly</td><td><a href="#E13">E13</a>, <a href="#E22">E22</a></td></tr>
<tr><td>Registration time</td><td>Arrival to token issued, with and without Scan &amp; Share</td><td><a href="#E08">E08</a></td></tr>
<tr><td>Call answer rate</td><td>Answered calls divided by offered calls, by hour</td><td><a href="#E11">E11</a>, <a href="#E12">E12</a></td></tr>
<tr><td>Cost per booking</td><td>Metered WhatsApp, voice and AI cost divided by bookings, per tenant</td><td><a href="#E05">E05</a>, <a href="#E22">E22</a></td></tr>
<tr><td>Assistant reply time</td><td>p95 of patient-message-in to reply-out, target under 5 s (20.3 s in Phase 1)</td><td><a href="#E10">E10</a></td></tr>
</tbody></table></div>
<h3 id="s2-2">2.2 Business measures (operations console)</h3>
<p>Monthly recurring revenue without usage, annual recurring revenue without onboarding fees, facility churn, net and gross revenue retention, gross margin after each tenant's metered costs, and months to recover customer acquisition cost. Definitions follow the BRD section "How SlotSense AI is sold"; they are built in <a href="#E05">E05</a>.</p>
</section>""")

    # 3 Personas
    if personas:
        rows = "".join(
            f'<tr><td class="id">{inline(p.get("name", ""))}</td><td>{inline(p.get("who", ""))}</td><td>{inline(p.get("needs", ""))}</td><td>{inline(p.get("channels", ""))}</td></tr>'
            for p in personas
        )
        body.append(f"""<section id="s3" aria-labelledby="s3-h">
<h2 id="s3-h">3. Personas</h2>
<p class="section-sub">Stories name one of these people. The names are used exactly in every story.</p>
<div class="table-wrap"><table class="data"><thead><tr><th scope="col">Persona</th><th scope="col">Who</th><th scope="col">Needs</th><th scope="col">Uses</th></tr></thead><tbody>{rows}</tbody></table></div>
</section>""")

    # 4 Epic catalog
    order = [eid for g in GROUPS for eid in g[3]]
    rows = []
    for eid in order:
        e = by_id.get(eid)
        if not e:
            rows.append(f'<tr><td class="id">{eid}</td><td colspan="7"><span class="pill blocked">Missing from the backlog parts</span></td></tr>')
            continue
        st = e.get("stories", [])
        rows.append(
            f'<tr><td class="id"><a href="#{eid}">{eid}</a></td><td>{inline(e.get("title", ""))}</td><td>{esc(e.get("feature", "") or "-")}</td>'
            f'<td>{esc(e.get("release", ""))}</td><td>{pills((e.get("priority", "").lower(), e.get("priority", "")))}</td><td>{inline(e.get("plans", ""))}</td>'
            f'<td>{len(st)}</td><td>{sum(int(s.get("points", 0)) for s in st)}</td></tr>'
        )
    body.append(f"""<section id="s4" aria-labelledby="s4-h">
<h2 id="s4-h">4. Epic catalog</h2>
<p class="section-sub">Thirty epics: eight platform enablers and one epic per feature.</p>
<div class="table-wrap"><table class="data"><thead><tr><th scope="col">Epic</th><th scope="col">Title</th><th scope="col">Feature</th><th scope="col">Release</th><th scope="col">Priority</th><th scope="col">Plans</th><th scope="col">Stories</th><th scope="col">Points</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
</section>""")

    # 5 Release plan
    rel_rows = []
    for rid, name, goal in RELEASES:
        rs = [s for s in all_stories if s.get("release") == rid]
        by_pr = Counter(s.get("priority") for s in rs)
        eps = sorted({s["id"].split("-S")[0] for s in rs}, key=lambda x: (x[0] != "P", x))
        rel_rows.append(
            f'<tr><td class="id">{rid}</td><td><b>{esc(name)}</b><br>{esc(goal)}</td><td>{len(rs)}</td><td>{sum(int(s.get("points", 0)) for s in rs)}</td>'
            f'<td>{by_pr.get("Must", 0)} / {by_pr.get("Should", 0)} / {by_pr.get("Could", 0)}</td><td>{", ".join(f"<a href=\"#{x}\">{x}</a>" for x in eps)}</td></tr>'
        )
    body.append(f"""<section id="s5" aria-labelledby="s5-h">
<h2 id="s5-h">5. Release plan</h2>
<p class="section-sub">Releases are ordered by dependency and by what can be sold. Calendar dates depend on team size, which is not decided yet.</p>
<div class="table-wrap"><table class="data"><thead><tr><th scope="col">Release</th><th scope="col">Goal</th><th scope="col">Stories</th><th scope="col">Points</th><th scope="col">Must / Should / Could</th><th scope="col">Epics with stories in it</th></tr></thead><tbody>{''.join(rel_rows)}</tbody></table></div>
<h3 id="s5-1">5.1 Dates that constrain the plan</h3>
<ul>
<li><b>31 December 2026:</b> every hospital's WhatsApp Business account must be billed in rupees, or Meta stops delivering its messages on 1 January 2027. This is an onboarding check in <a href="#E03">E03</a> and <a href="#E05">E05</a>.</li>
<li><b>13 May 2027:</b> the DPDP Rules' core duties apply (notice and consent, safeguards, 72-hour breach reports, rights handling, one-year log retention). <a href="#E02">E02</a> ships in R1.</li>
<li><b>ABDM go-live</b> needs empanelled functional testing, a WASA audit by a CERT-In-empanelled firm and an NHA demo, about two to four months. <a href="#E08">E08</a> starts early in R2.</li>
</ul>
</section>""")

    # Epic groups
    for gid, gname, gsub, ids in GROUPS:
        blocks = "\n".join(epic_block(by_id[i], known) for i in ids if i in by_id)
        body.append(f'<section id="{gid}" aria-labelledby="{gid}-h">\n<h2 id="{gid}-h">{esc(gname)}</h2>\n<p class="section-sub">{esc(gsub)}</p>\n{blocks}\n</section>')

    # NFRs
    if nfrs:
        rows = "".join(
            f'<tr id="{esc(n["id"])}"><td class="id">{esc(n["id"])}</td><td>{inline(n.get("requirement", ""))}</td><td>{inline(n.get("target", ""))}</td><td>{inline(n.get("verify", ""))}</td><td>{inline(n.get("source", ""))}</td></tr>'
            for n in nfrs
        )
        body.append(f"""<section id="s-nfr" aria-labelledby="s-nfr-h">
<h2 id="s-nfr-h">Non-functional requirements</h2>
<p class="section-sub">Product-wide qualities. Each one is tested, and stories that touch an area must keep it true.</p>
<div class="table-wrap"><table class="data"><thead><tr><th scope="col">ID</th><th scope="col">Requirement</th><th scope="col">Target</th><th scope="col">How it is verified</th><th scope="col">Source</th></tr></thead><tbody>{rows}</tbody></table></div>
</section>""")

    # Dependencies and traceability
    dep_rows = "".join(
        f'<tr><td class="id"><a href="#{eid}">{eid}</a></td><td>{", ".join(ref(d, known) for d in by_id[eid].get("depends_on", [])) or "None"}</td>'
        f'<td>{", ".join(f"<a href=\"#{x}\">{x}</a>" for x in order if eid in by_id.get(x, {}).get("depends_on", [])) or "None"}</td></tr>'
        for eid in order if eid in by_id
    )
    comp: dict[str, list[str]] = defaultdict(list)
    for e in epics:
        for c in e.get("compliance", []):
            comp[c].append(e["id"])
    comp_rows = "".join(
        f'<tr><td>{inline(c)}</td><td>{", ".join(f"<a href=\"#{x}\">{x}</a>" for x in ids)}</td></tr>' for c, ids in sorted(comp.items())
    )
    body.append(f"""<section id="s-trace" aria-labelledby="s-trace-h">
<h2 id="s-trace-h">Dependencies and traceability</h2>
<p class="section-sub">What each epic needs first, what it unblocks, and which rule or standard each epic satisfies.</p>
<h3 id="s-trace-1">Epic dependencies</h3>
<div class="table-wrap"><table class="data"><thead><tr><th scope="col">Epic</th><th scope="col">Depends on</th><th scope="col">Unblocks</th></tr></thead><tbody>{dep_rows}</tbody></table></div>
<h3 id="s-trace-2">Regulation and standard to epic</h3>
<div class="table-wrap"><table class="data"><thead><tr><th scope="col">Requirement</th><th scope="col">Epics</th></tr></thead><tbody>{comp_rows}</tbody></table></div>
</section>""")

    # Open items
    nv = [f"{s['id']}: {s['notes']}" for s in all_stories if "Not verified" in s.get("notes", "")]
    if nv:
        body.append(
            '<section id="s-open" aria-labelledby="s-open-h">\n<h2 id="s-open-h">Open questions and items to verify</h2>\n'
            '<p class="section-sub">Stories that depend on a fact not yet confirmed. Each needs an answer or a spike before it is pulled into a sprint.</p>\n'
            + bullet(nv) + "\n</section>"
        )

    html = page(
        filename="SlotSense-AI-Phase-2-Product-Backlog.html",
        doc_name="Product backlog",
        h1="Phase 2 product backlog: epics, user stories and acceptance criteria",
        lead=(f"Everything Phase 2 will build, as {len(epics)} epics and {len(all_stories)} user stories with {total_ac} testable acceptance criteria. "
              "Engineers pull stories from here in release order; the task tracker breaks each story into frontend, backend and other tasks."),
        owner="Product owner",
        status="Version 1, for review",
        body="\n".join(body),
        footer_html=footer(
            ["SlotSense-AI-Phase-2-BRD.html and Hospital chain SaaS phase 2 features.md (version 3, 12 December 2026)",
             "research_notes/Hospital SaaS phase 2 additions and research_notes/Hospital chain SaaS phase 2 features",
             "Phase 1 code in apps/backend and apps/web, read on 12 December 2026"],
            [],
            "Story points are relative estimates for planning, not commitments. Figures quoted in stories come from the BRD and its research notes.",
        ),
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(html, encoding="utf-8")
    print(f"wrote {OUT} ({len(html) // 1024} KB): {len(epics)} epics, {len(all_stories)} stories, {total_ac} AC, {total_pts} pts")


if __name__ == "__main__":
    main()
