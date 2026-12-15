"""Render the Phase 2 task tracker HTML from the task JSON parts and the backlog JSON parts."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from kit import esc, footer, inline, page

HERE = Path(__file__).parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "out" / "SlotSense-AI-Phase-2-Task-Tracker.html"
BACKLOG = "SlotSense-AI-Phase-2-Product-Backlog.html"
LAYERS = ["BE", "FE", "DB", "AI", "INT", "OPS", "SEC", "QA", "DOC"]
LAYER_NAMES = {"BE": "Backend", "FE": "Frontend", "DB": "Database", "AI": "AI and agent", "INT": "Integrations",
               "OPS": "Infrastructure and operations", "SEC": "Security", "QA": "Tests", "DOC": "Documentation"}
STATUSES = [("todo", "To do"), ("doing", "In progress"), ("review", "In review"), ("blocked", "Blocked"), ("deferred", "Deferred"), ("done", "Done")]
STATUS_LABEL = dict(STATUSES)
STATUS_FILE = HERE / "tracker" / "status.json"
ORDER = [f"P{i}" for i in range(1, 9)] + [f"E{i:02d}" for i in range(1, 23)]
AGENTS = {"slotsense-solution-architect", "slotsense-product-owner", "slotsense-backend-engineer", "slotsense-database-engineer",
          "slotsense-ai-engineer", "slotsense-integration-engineer", "slotsense-frontend-engineer", "slotsense-ui-designer",
          "slotsense-security-engineer", "slotsense-healthcare-compliance-analyst", "slotsense-devops-engineer", "slotsense-qa-engineer"}
HOURS = {1, 2, 3, 4, 6, 8, 12, 16}
STORY_RE = re.compile(r"^[EP]\d{1,2}-S\d{2}$")
ROW_RE = re.compile(r'<tr id="([^"]+)" data-task[^>]*>.*?<td class="st">(.*?)</td><td(?: class="upd")?>(.*?)</td></tr>', re.S)
LOG_RE = re.compile(r'<section id="s4".*?<tbody>(.*?)</tbody>', re.S)

EXTRA_CSS = """
  table.tasks td:nth-child(4) { min-width: 320px; }
  table.tasks td .detail { display: block; color: var(--muted); font-size: 13px; margin-top: 4px; }
  table.tasks tr.epic-row td { background: var(--panel); font: 600 13.5px/1.4 var(--body); color: var(--text); }
  .layer-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; margin-top: 16px; }
  .count-line { font-size: 13px; color: var(--muted); margin-top: 4px; }
  .pill.deferred { background: var(--panel); border-style: dashed; color: var(--muted); }
  td.upd .note { display: block; color: var(--muted); font-size: 12.5px; margin-top: 2px; }
"""

SCRIPT = """<script>
(() => {
  const rows = Array.from(document.querySelectorAll('table.tasks tbody tr[data-task]'));
  const epicRows = Array.from(document.querySelectorAll('table.tasks tbody tr.epic-row'));
  const statusOf = (r) => (r.querySelector('td.st .pill') || {}).className?.split(' ').find(c => c !== 'pill') || 'todo';
  const hours = (r) => Number(r.dataset.hours || 0);
  function pct(n, d) { return d ? Math.round((n / d) * 100) : 0; }
  function summarise() {
    const all = rows.length, done = rows.filter(r => statusOf(r) === 'done');
    const totalH = rows.reduce((a, r) => a + hours(r), 0), doneH = done.reduce((a, r) => a + hours(r), 0);
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    set('k-total', all); set('k-done', done.length);
    set('k-doing', rows.filter(r => ['doing', 'review'].includes(statusOf(r))).length);
    set('k-blocked', rows.filter(r => statusOf(r) === 'blocked').length);
    set('k-deferred', rows.filter(r => statusOf(r) === 'deferred').length);
    set('k-pct', pct(done.length, all) + '%'); set('k-hours', pct(doneH, totalH) + '%');
    document.querySelectorAll('[data-progress]').forEach(el => {
      const [key, val] = el.dataset.progress.split(':');
      const sub = rows.filter(r => r.dataset[key] === val);
      const d = sub.filter(r => statusOf(r) === 'done').length;
      const p = pct(d, sub.length);
      el.querySelector('.count-line').textContent = d + ' of ' + sub.length + ' tasks done (' + p + '%)';
      el.querySelector('.bar > i').style.width = p + '%';
    });
  }
  const f = { release: document.getElementById('f-release'), epic: document.getElementById('f-epic'), layer: document.getElementById('f-layer'),
              status: document.getElementById('f-status'), agent: document.getElementById('f-agent'), q: document.getElementById('f-q') };
  function apply() {
    const q = (f.q.value || '').trim().toLowerCase();
    let shown = 0;
    rows.forEach(r => {
      const ok = (!f.release.value || r.dataset.release === f.release.value) && (!f.epic.value || r.dataset.epic === f.epic.value)
        && (!f.layer.value || r.dataset.layer === f.layer.value) && (!f.status.value || statusOf(r) === f.status.value)
        && (!f.agent.value || r.dataset.agent === f.agent.value) && (!q || r.textContent.toLowerCase().includes(q));
      r.hidden = !ok; if (ok) shown++;
    });
    epicRows.forEach(er => { er.hidden = !rows.some(r => !r.hidden && r.dataset.epic === er.dataset.epicHead); });
    document.getElementById('f-count').textContent = shown + ' of ' + rows.length + ' tasks shown';
  }
  Object.values(f).forEach(el => el && el.addEventListener('input', apply));
  summarise(); apply();
})();
</script>"""


def load_json(pattern: str) -> list[dict]:
    out: list[dict] = []
    for p in sorted(HERE.glob(pattern)):
        out.append(json.loads(p.read_text(encoding="utf-8")))
    return out


def main() -> None:
    stories: dict[str, dict] = {}
    epics: dict[str, dict] = {}
    for part in load_json("backlog/part-*.json"):
        for e in part.get("epics", []):
            epics[e["id"]] = e
            for s in e.get("stories", []):
                stories[s["id"]] = s
    tasks: list[dict] = []
    for part in load_json("tracker/tasks-*.json"):
        tasks += part.get("tasks", [])
    seen: set[str] = set()
    problems: list[str] = []
    for t in tasks:
        if t["id"] in seen:
            problems.append(f"duplicate {t['id']}")
        seen.add(t["id"])
        if t["story"] not in stories:
            problems.append(f"{t['id']}: unknown story {t['story']}")
        if t.get("layer") not in LAYERS:
            problems.append(f"{t['id']}: bad layer {t.get('layer')}")
    story_tasks: dict[str, list[str]] = defaultdict(list)
    for t in sorted(tasks, key=lambda t: t["id"]):
        story_tasks[t["story"]].append(t["id"])
    rel_of = {sid: s.get("release", "") for sid, s in stories.items()}
    covered: set[str] = set()
    for t in tasks:
        if t.get("agent") not in AGENTS:
            problems.append(f"{t['id']}: unknown agent {t.get('agent')}")
        if int(t.get("estimate_h", 0)) not in HOURS:
            problems.append(f"{t['id']}: estimate {t.get('estimate_h')} not allowed")
        n_ac = len(stories.get(t["story"], {}).get("acceptance", []))
        for a in t.get("acs", []):
            if not a.startswith(t["story"] + "-AC") or not a.rsplit("AC", 1)[1].isdigit() or not 1 <= int(a.rsplit("AC", 1)[1]) <= n_ac:
                problems.append(f"{t['id']}: criterion {a} is not in story {t['story']}")
            covered.add(a)
        for d in t.get("depends_on", []):
            if d in seen:
                dep_story = d.rsplit("-T", 1)[0]
            elif STORY_RE.match(d) and d in stories:
                dep_story = d
            else:
                problems.append(f"{t['id']}: dependency {d} does not resolve")
                continue
            if rel_of.get(dep_story, "") > rel_of.get(t["story"], ""):
                problems.append(f"{t['id']}: depends on {d} in a later release")
    for sid, s in stories.items():
        for i in range(1, len(s.get("acceptance", [])) + 1):
            if f"{sid}-AC{i}" not in covered and sid in story_tasks:
                problems.append(f"{sid}-AC{i}: no task covers it")
        if sid in story_tasks and not any(t["layer"] == "QA" for t in tasks if t["story"] == sid):
            problems.append(f"{sid}: no QA task")
    graph = {t["id"]: [x for d in t.get("depends_on", []) for x in ([d] if d in seen else story_tasks.get(d, []))] for t in tasks}
    state: dict[str, int] = {}

    def visit(n: str, path: list[str]) -> None:
        state[n] = 1
        for m in graph.get(n, []):
            if state.get(m) == 1:
                problems.append("cycle: " + " -> ".join(path[path.index(m):] + [m]) if m in path else f"cycle at {m}")
            elif not state.get(m):
                visit(m, path + [m])
        state[n] = 2

    sys.setrecursionlimit(20000)
    for n in graph:
        if not state.get(n):
            visit(n, [n])
    missing_stories = sorted(set(stories) - {t["story"] for t in tasks})
    if problems:
        print(f"PROBLEMS ({len(problems)}):", *problems[:60], sep="\n  ")
    if missing_stories:
        print(f"stories without tasks ({len(missing_stories)}):", missing_stories[:40])
    kept: dict[str, tuple[str, str]] = {}
    old_log = ""
    if OUT.exists():
        old = OUT.read_text(encoding="utf-8")
        kept = {m.group(1): (m.group(2), m.group(3)) for m in ROW_RE.finditer(old)}
        lm = LOG_RE.search(old)
        old_log = lm.group(1) if lm else ""
        print(f"kept status for {sum(1 for v in kept.values() if 'pill todo' not in v[0])} started tasks and the change log")
    status_data = json.loads(STATUS_FILE.read_text(encoding="utf-8")) if STATUS_FILE.exists() else {"tasks": {}, "log": []}
    for tid, st in status_data["tasks"].items():
        commit = f' <code>{esc(st["commit"])}</code>' if st.get("commit") else ""
        note = f'<span class="note">{inline(st["note"])}</span>' if st.get("note") else ""
        kept[tid] = (f'<span class="pill {st["status"]}">{STATUS_LABEL[st["status"]]}</span>', f'{esc(st["date"])}{commit}{note}')
    if status_data["log"]:
        old_log = "".join(
            f'<tr><td>{esc(e["date"])}</td><td>{esc(", ".join(e["tasks"]) if len(e["tasks"]) <= 6 else e["tasks"][0] + " and " + str(len(e["tasks"]) - 1) + " more")}</td>'
            f'<td>{STATUS_LABEL[e["status"]]}{(" in " + esc(e["commit"])) if e.get("commit") else ""}</td><td>{inline(e.get("note", ""))}</td></tr>'
            for e in reversed(status_data["log"])) + '<tr><td>12 December 2026</td><td>All</td><td>Tracker created from backlog version 1 and LLD version 1</td><td>No development had started</td></tr>'

    def epic_of(story_id: str) -> str:
        return story_id.split("-S")[0]

    by_epic: dict[str, list[dict]] = defaultdict(list)
    for t in tasks:
        by_epic[epic_of(t["story"])].append(t)

    rows: list[str] = []
    for eid in ORDER:
        ts = sorted(by_epic.get(eid, []), key=lambda t: (t["story"], t["id"]))
        if not ts:
            continue
        e = epics.get(eid, {})
        rows.append(f'<tr class="epic-row" data-epic-head="{eid}"><td colspan="9"><a href="{BACKLOG}#{eid}">{eid}</a> {inline(e.get("title", ""))}</td></tr>')
        for t in ts:
            s = stories.get(t["story"], {})
            rel = s.get("release", e.get("release", ""))
            deps = ", ".join(
                f'<a href="#{esc(d)}">{esc(d)}</a>' if d in seen
                else f'<a href="#{esc(story_tasks[d][0])}" title="All tasks of story {esc(d)}">{esc(d)} (story)</a>' if d in story_tasks
                else esc(d)
                for d in t.get("depends_on", [])) or "-"
            st_cell, upd_cell = kept.get(t["id"], ('<span class="pill todo">To do</span>', "-"))
            acs = ", ".join(f'<a href="{BACKLOG}#{esc(a)}">{esc(a.split("-")[-1])}</a>' for a in t.get("acs", []))
            rows.append(
                f'<tr id="{esc(t["id"])}" data-task data-epic="{eid}" data-release="{esc(rel)}" data-layer="{esc(t["layer"])}" '
                f'data-agent="{esc(t.get("agent", ""))}" data-hours="{int(t.get("estimate_h", 0))}">'
                f'<td class="id">{esc(t["id"])}</td>'
                f'<td><a href="{BACKLOG}#{esc(t["story"])}">{esc(t["story"])}</a><span class="detail">{inline(s.get("title", ""))}</span></td>'
                f'<td><span class="pill">{esc(t["layer"])}</span></td>'
                f'<td>{inline(t.get("title", ""))}<span class="detail">{inline(t.get("detail", ""))}{(" ACs: " + acs) if acs else ""}</span></td>'
                f'<td>{esc(t.get("agent", ""))}</td><td>{int(t.get("estimate_h", 0))}</td><td>{deps}</td>'
                f'<td class="st">{st_cell}</td><td class="upd">{upd_cell}</td></tr>'
            )

    rel_opts = "".join(f'<option value="{r}">{r}</option>' for r in ["R0", "R1", "R2", "R3"])
    epic_opts = "".join(f'<option value="{e}">{e} {esc(epics.get(e, {}).get("title", ""))}</option>' for e in ORDER if e in by_epic)
    layer_opts = "".join(f'<option value="{l}">{l} {LAYER_NAMES[l]}</option>' for l in LAYERS)
    status_opts = "".join(f'<option value="{k}">{v}</option>' for k, v in STATUSES)
    agents = sorted({t.get("agent", "") for t in tasks})
    agent_opts = "".join(f'<option value="{esc(a)}">{esc(a)}</option>' for a in agents)

    layer_cards = "".join(
        f'<div class="kpi" data-progress="layer:{l}"><span>{LAYER_NAMES[l]} ({l})</span><b>{sum(1 for t in tasks if t["layer"] == l)}</b>'
        f'<div class="bar"><i style="width:0%"></i></div><div class="count-line"></div></div>'
        for l in LAYERS if any(t["layer"] == l for t in tasks)
    )
    rel_cards = "".join(
        f'<div class="kpi" data-progress="release:{r}"><span>Release {r}</span><b>{sum(1 for t in tasks if stories.get(t["story"], {}).get("release") == r)}</b>'
        f'<div class="bar"><i style="width:0%"></i></div><div class="count-line"></div></div>'
        for r in ["R0", "R1", "R2", "R3"]
    )
    total_h = sum(int(t.get("estimate_h", 0)) for t in tasks)
    by_layer_h = Counter()
    for t in tasks:
        by_layer_h[t["layer"]] += int(t.get("estimate_h", 0))
    agent_rows = "".join(
        f'<tr><td>{esc(a)}</td><td>{sum(1 for t in tasks if t.get("agent") == a)}</td><td>{sum(int(t.get("estimate_h", 0)) for t in tasks if t.get("agent") == a)}</td></tr>'
        for a in agents
    )

    body = f"""<section id="s1" aria-labelledby="s1-h">
<h2 id="s1-h">1. Progress</h2>
<p class="section-sub">Counts update from the status column when the page loads. {len(tasks)} tasks across {len(by_epic)} epics and {len({t['story'] for t in tasks})} stories, about {total_h:,} ideal engineering hours.</p>
<div class="kpis">
<div class="kpi"><b id="k-total">{len(tasks)}</b><span>Tasks</span></div>
<div class="kpi"><b id="k-done">0</b><span>Done</span></div>
<div class="kpi"><b id="k-doing">0</b><span>In progress or review</span></div>
<div class="kpi"><b id="k-blocked">0</b><span>Blocked</span></div>
<div class="kpi"><b id="k-deferred">0</b><span>Deferred (DevOps, later)</span></div>
<div class="kpi"><b id="k-pct">0%</b><span>Done, by task count</span></div>
<div class="kpi"><b id="k-hours">0%</b><span>Done, by estimated hours</span></div>
</div>
<h3 id="s1-1">1.1 Frontend, backend and other layers</h3>
<div class="layer-grid">{layer_cards}</div>
<h3 id="s1-2">1.2 Releases</h3>
<div class="layer-grid">{rel_cards}</div>
<h3 id="s1-3">1.3 Work per agent</h3>
<div class="table-wrap"><table class="data"><thead><tr><th scope="col">Agent</th><th scope="col">Tasks</th><th scope="col">Estimated hours</th></tr></thead><tbody>{agent_rows}</tbody></table></div>
</section>
<section id="s2" aria-labelledby="s2-h">
<h2 id="s2-h">2. How to use and update this tracker</h2>
<ul>
<li><b>Order of work.</b> Take tasks release by release (R0, then R1, R2, R3), and inside a release by dependency: a task starts only when everything in its "Depends on" column is Done.</li>
<li><b>Who does it.</b> The Agent column names the Claude Code agent (in <code>.claude/agents/</code>) that owns the task; it calls the matching skills. Reviews by the security engineer and the healthcare compliance analyst are separate SEC tasks.</li>
<li><b>Statuses.</b> {"".join(f'<span class="pill {k}">{v}</span> ' for k, v in STATUSES)}. Change only the status pill (its class and text), the Updated date and the Commit cell of the task's row. Progress counts recompute on load.</li>
<li><b>Done means verified.</b> Mark a task Done only after its acceptance-criteria tests pass and the definition of done in the <a href="{BACKLOG}#s1-2">backlog</a> holds; put the commit hash in the last column. If a check could not run, the task stays In review and the reason goes in the change log below.</li>
<li><b>Blocked.</b> Say what blocks it in the change log, with the date.</li>
<li><b>New work.</b> Scope changes go to the backlog first (a new story or criterion), then get tasks here with the next free number.</li>
<li><b>Dependencies.</b> A task id means that task; a story id marked (story) means every task of that story.</li>
<li><b>Regenerating.</b> <code>render_tracker.py</code> rebuilds this page from the task JSON and keeps every row's status, Updated / commit cell and the change log from the current page.</li>
</ul>
</section>
<section id="s3" aria-labelledby="s3-h">
<h2 id="s3-h">3. All tasks</h2>
<p class="section-sub">Filter by release, epic, layer, status or agent, or search any text. Story links open the story and its acceptance criteria in the backlog.</p>
<div class="controls" role="search">
<label>Release<select id="f-release"><option value="">All</option>{rel_opts}</select></label>
<label>Epic<select id="f-epic"><option value="">All</option>{epic_opts}</select></label>
<label>Layer<select id="f-layer"><option value="">All</option>{layer_opts}</select></label>
<label>Status<select id="f-status"><option value="">All</option>{status_opts}</select></label>
<label>Agent<select id="f-agent"><option value="">All</option>{agent_opts}</select></label>
<label>Search<input id="f-q" type="search" placeholder="Task, file, table"></label>
<p id="f-count" class="count-line" aria-live="polite"></p>
</div>
<div class="table-wrap"><table class="data tasks">
<thead><tr><th scope="col">Task</th><th scope="col">Story</th><th scope="col">Layer</th><th scope="col">What to build</th><th scope="col">Agent</th><th scope="col">Hours</th><th scope="col">Depends on</th><th scope="col">Status</th><th scope="col">Updated / commit</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody></table></div>
</section>
<section id="s4" aria-labelledby="s4-h">
<h2 id="s4-h">4. Change log</h2>
<p class="section-sub">One line per tracker update: date, task ids, what changed, evidence or blocker.</p>
<div class="table-wrap"><table class="data"><thead><tr><th scope="col">Date</th><th scope="col">Tasks</th><th scope="col">Change</th><th scope="col">Evidence or blocker</th></tr></thead>
<tbody>{old_log or '<tr><td>12 December 2026</td><td>All</td><td>Tracker created from backlog version 1 and LLD version 1</td><td>No development has started</td></tr>'}</tbody></table></div>
</section>"""

    html = page(
        filename="SlotSense-AI-Phase-2-Task-Tracker.html",
        doc_name="Task tracker",
        h1="Phase 2 task breakdown and tracker for frontend, backend and platform work",
        lead=(f"Every backlog story broken into {len(tasks)} build, test, security and documentation tasks, each with an owner agent, an estimate and its dependencies. "
              "Development updates the status of each task here, with the commit that proves it."),
        owner="Delivery lead (coordinator)",
        status="Version 1, no task started",
        body=body,
        footer_html=footer(["Product backlog version 1 (stories and acceptance criteria)", "Low-level design version 1 (modules, tables, endpoints)"], [],
                           "Estimates are ideal engineering hours for planning; they include tests for the task."),
        extra_css=EXTRA_CSS,
        script=SCRIPT,
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(html, encoding="utf-8")
    if problems or missing_stories:
        sys.exit(f"tracker written with {len(problems)} problems and {len(missing_stories)} stories without tasks")
    print(f"wrote {OUT} ({len(html) // 1024} KB): {len(tasks)} tasks, {total_h} h; by layer hours {dict(by_layer_h)}")


if __name__ == "__main__":
    main()
