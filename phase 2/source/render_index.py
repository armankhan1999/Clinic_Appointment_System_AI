"""Render phase 2/index.html: the map of Phase 2 documents and how they are used during development."""

from __future__ import annotations

import sys
from pathlib import Path

from kit import page

OUT = Path(sys.argv[1])
STATS = sys.argv[2] if len(sys.argv) > 2 else ""

DOCS = [
    ("SlotSense-AI-Phase-2-BRD.html", "Business requirements (BRD)", "Product owner",
     "What Phase 2 builds and why: 22 features in five groups, the evidence behind each, plans, pricing model, usage costs, tax and the multi-tenant changes. The markdown file next to it holds the full evidence.",
     "Deciding scope and checking a feature's intent"),
    ("SlotSense-AI-Phase-2-Product-Backlog.html", "Product backlog", "Product owner",
     "Epics E01-E22 (one per feature) and platform enablers P1-P8, every user story with Given/When/Then acceptance criteria, non-functional requirements, the release plan R0-R3, and the definitions of ready and done.",
     "Picking up a story; writing its tests"),
    ("SlotSense-AI-Phase-2-HLD.html", "High-level design", "Principal solution architect",
     "System context, containers, AWS Mumbai deployment and DR, multi-tenancy, identity, data, integration, AI, security summary, observability, scalability, cost, and architecture decisions ADR-201 onward.",
     "Understanding where a change fits and which decisions bind it"),
    ("SlotSense-AI-Phase-2-LLD.html", "Low-level design", "Principal engineers",
     "Conventions, database topology and every table, the migration plan from Phase 1, data lifecycle, backend modules, the API catalogue, events and queues, the agent graph, adapters, error and configuration catalogues, frontend routes and end-to-end sequences.",
     "Building a task: exact tables, endpoints, events and routes"),
    ("SlotSense-AI-Phase-2-Security-Architecture.html", "Security architecture", "Security engineer",
     "Data classification, trust boundaries, the threat catalogue (TH-nn), controls (CTL-nn), mappings to OWASP Top 10:2025, API Top 10 2023, LLM Top 10 2025, Agentic Top 10 2026 and ASVS 5.0.0, the India compliance matrix, secure SDLC, incident response and the security test plan.",
     "Security reviews, VAPT and WASA preparation, hospital questionnaires"),
    ("SlotSense-AI-Phase-2-Task-Tracker.html", "Task breakdown and tracker", "Delivery lead",
     "Every story broken into frontend, backend, database, AI, integration, infrastructure, security, test and documentation tasks, with owner agent, estimate, dependencies, status and commit.",
     "Daily: what to do next and what is done"),
]


def main() -> None:
    rows = "".join(
        f'<tr><td class="id"><a href="{f}">{name}</a></td><td>{desc}</td><td>{use}</td><td>{owner}</td></tr>' for f, name, owner, desc, use in DOCS
    )
    body = f"""<section id="s1" aria-labelledby="s1-h">
<h2 id="s1-h">1. The documents</h2>
<p class="section-sub">{STATS}</p>
<div class="table-wrap"><table class="data"><thead><tr><th scope="col">Document</th><th scope="col">What it settles</th><th scope="col">Use it when</th><th scope="col">Owner</th></tr></thead><tbody>{rows}</tbody></table></div>
</section>
<section id="s2" aria-labelledby="s2-h">
<h2 id="s2-h">2. How the documents connect</h2>
<figure><pre class="diagram">
 BRD  F1 ... F22 ──────────────▶  Backlog  E01 ... E22 (= F1 ... F22), P1 ... P8
                                    │  story E07-S01, criteria E07-S01-AC1 ... AC5
                                    ▼
 HLD  ADR-201 ... ◀────────────▶  LLD  tables #tbl-…, endpoints #api-…, events #evt-…
                                    │
 Security  TH-nn ─▶ CTL-nn ─────────┤
                                    ▼
                         Task tracker  E07-S01-T01 [DB] … T05 [QA]
                                    │  owner agent, status, commit
                                    ▼
                         Code on branch dev  ─▶  tests prove E07-S01-AC1 …
</pre><figcaption>Every task traces back to a story, its acceptance criteria, the feature in the BRD, and the design sections and security controls it must respect.</figcaption></figure>
<h3 id="s2-1">2.1 Order of authority</h3>
<p>If two documents disagree, the BRD wins on scope, the backlog on behaviour, the HLD on architecture, the LLD on implementation detail and the security architecture on controls. A disagreement is a defect: raise it, fix the document, then continue.</p>
</section>
<section id="s3" aria-labelledby="s3-h">
<h2 id="s3-h">3. How development uses them</h2>
<ol>
<li>Take the next unblocked task for the current release from the task tracker.</li>
<li>Read its story and acceptance criteria in the backlog, then the LLD sections it names, the HLD decisions that apply and the security controls for its area.</li>
<li>The owner agent in <code>.claude/agents/</code> does the work with its preloaded skills: test first, build, run every check, verify live.</li>
<li>Update the tracker row (status, date, commit) and its change log. A task is done only with passing tests and evidence.</li>
<li>Commit on the <code>dev</code> branch with a Conventional Commit that names the task ids. Nothing goes to <code>main</code>.</li>
</ol>
</section>"""
    html = page(
        filename="index.html", doc_name="Document map",
        h1="Phase 2 documents for building SlotSense AI as a hospital-chain SaaS",
        lead="Six documents take Phase 2 from business requirements to tracked engineering tasks. Start with the BRD for intent, use the backlog and the designs to build, and keep the tracker current as work lands.",
        owner="Delivery lead", status="Version 1, for review", body=body,
        footer_html="<p>All documents are self-contained HTML with no external requests. They live in the repository under <code>phase 2/</code> on the <code>dev</code> branch.</p>",
        toc=False,
    )
    OUT.write_text(html, encoding="utf-8")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
