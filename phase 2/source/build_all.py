"""Rebuild every Phase 2 page into the `phase 2/` folder and validate the whole set.

Usage (from anywhere): python "phase 2/source/build_all.py" [--skip-generators]

Steps, in order; the script stops at the first failing step:
1. Backlog JSON from its generators (validated), then the epic NFR links.
2. The backlog page (security checks link to it), then generated design sections: data LLD section 3 and its notes, security parts 01-19 and 20 onward.
3. The pages: backlog, HLD, LLD, security architecture, task tracker (keeps statuses and the change log), index.
4. check_html.py over every page in `phase 2/` (tags, ids, in-page and cross-document links).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
PY = sys.executable


def run(args: list[str], cwd: Path) -> None:
    print(f"$ ({cwd.relative_to(HERE.parent) if cwd != HERE else 'source'}) {' '.join(args)}", flush=True)
    r = subprocess.run([PY, *args], cwd=cwd)
    if r.returncode != 0:
        sys.exit(f"step failed with exit code {r.returncode}: {' '.join(args)}")


def stats() -> str:
    stories = criteria = 0
    for p in sorted((HERE / "backlog").glob("part-*.json")):
        for e in json.loads(p.read_text(encoding="utf-8"))["epics"]:
            stories += len(e["stories"])
            criteria += sum(len(s["acceptance"]) for s in e["stories"])
    tasks = hours = 0
    for p in sorted((HERE / "tracker").glob("tasks-*.json")):
        ts = json.loads(p.read_text(encoding="utf-8"))["tasks"]
        tasks += len(ts)
        hours += sum(int(t.get("estimate_h", 0)) for t in ts)
    meta_tables = json.loads((HERE / "lld" / "data" / "meta.json").read_text(encoding="utf-8")).get("tables", {})
    tables = sum(len(v) for v in meta_tables.values()) if isinstance(meta_tables, dict) else len(meta_tables)
    adrs = len({m for p in (HERE / "hld").glob("part-*.html") for m in re.findall(r'id="(ADR-\d+)"', p.read_text(encoding="utf-8"))})
    controls = json.loads((HERE / "security" / "controls.json").read_text(encoding="utf-8"))
    controls = controls if isinstance(controls, list) else controls.get("controls", [])
    threats = len({m for p in (HERE / "security").glob("part-*.html") for m in re.findall(r'id="(TH-\d+)"', p.read_text(encoding="utf-8"))})
    t = f"{tables} tables and views, " if tables else ""
    return (f"Version 1: {stories} stories with {criteria:,} acceptance criteria; {adrs} architecture decisions; {t}"
            f"{threats} threats and {len(controls)} controls; {tasks:,} tasks, about {hours:,} ideal engineering hours.")


def main() -> None:
    skip_gen = "--skip-generators" in sys.argv
    bl = HERE / "backlog"
    run(["-I", "build_a.py", "."], bl)
    run(["-I", "build_b.py", "."], bl)
    run(["-I", "build_c.py", "."], bl)
    run(["apply_nfr_map.py"], bl)
    run(["render_backlog.py", str(OUT / "SlotSense-AI-Phase-2-Product-Backlog.html")], HERE)
    if not skip_gen:
        data = HERE / "lld" / "data"
        for script in ("render_s3.py", "write_notes_a.py", "write_meta.py"):
            if (data / "src" / script).exists():
                run([f"src/{script}"], data)
        sa, sb = HERE / "security" / "src-a", HERE / "security" / "src-b"
        if (sa / "gen.py").exists():
            run(["gen.py"], sa)
        for script in ("build_b.py", "build_meta.py"):
            if (sb / script).exists():
                run([script], sb)
    for kind in ("hld", "lld", "security"):
        run(["assemble_doc.py", kind, str(OUT)], HERE)
    run(["render_tracker.py", str(OUT / "SlotSense-AI-Phase-2-Task-Tracker.html")], HERE)
    run(["render_index.py", str(OUT / "index.html"), stats()], HERE)
    pages = sorted(str(p) for p in OUT.glob("*.html"))
    run(["check_html.py", *pages], HERE)
    print("all pages rebuilt and validated")


if __name__ == "__main__":
    main()
