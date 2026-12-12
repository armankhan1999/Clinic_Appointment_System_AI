# How the Phase 2 documents are built

The pages in `phase 2/` are generated from the sources in this folder. Edit the sources, never the generated HTML
(the one exception is the task tracker's status cells, which the delivery workflow edits in place).

## Rebuild everything
```powershell
python "phase 2/source/build_all.py"
```
It stops at the first failing step and ends with `all pages rebuilt and validated`. Steps:
1. Backlog JSON from its generators, each with a validator: `backlog/build_a.py` (P1-P8, E01, E02, E05; sources in
   `backlog/a_src/`), `backlog/build_b.py` (E03, E04, E06-E12; `backlog/b_*.py`), `backlog/build_c.py` (E13-E22;
   `backlog/c*.py`), then `backlog/apply_nfr_map.py` (epic NFR links for parts B and C from `backlog/nfr_map.json`).
2. Generated design sections: data LLD section 3 (`lld/data/src/render_s3.py` from `lld/data/src/ctx-*.txt`, then
   `write_notes_a.py`, `write_meta.py`); security parts 01-19 (`security/src-a/gen.py`) and 20 onward
   (`security/src-b/build_b.py`, `build_meta.py`).
3. Pages: `render_backlog.py`, `assemble_doc.py hld|lld|security` (hand-written fragments in `hld/`, `lld/backend/`,
   `lld/frontend/`, plus the generated ones), `render_tracker.py` (tasks from `tracker/tasks-t1.json` ... `t6.json`, each
   built by `tracker/src_t<n>/build.py` and checked by `validate.py`), `render_index.py`.
4. `check_html.py` over every page: balanced tags, unique ids, and every in-page and cross-document link.

Use `--skip-generators` to rebuild pages from the current JSON and fragments only.

## The task tracker during development
`render_tracker.py` keeps every row's status pill, Updated / commit cell and the change log from the current
`phase 2/SlotSense-AI-Phase-2-Task-Tracker.html`, so regenerating after a backlog or task change loses no progress.
It exits non-zero when a dependency cycle, an unresolved dependency or a story without tasks exists.

## Shared look
`doc-kit.css` (brand tokens, layout, tables, pills, responsive and print rules) and `kit.py` (page shell, table of
contents with a current-section highlight, footer) are used by every page. `doc-template.html` shows the shell.

## Working files kept for traceability
`DESIGN-BRIEF.md` (architecture brief the documents were written from), `KNOWN-CONFLICTS.md`, `REVIEW-ITEMS.md`,
`TASK-FINDINGS.md`, `PO-PASS.md`, `GAP-FILL.md`, `RENAMES.md`, `tracker/PO-CHANGES.md` and `tracker/UPDATE-PASS.md`
record how cross-document conflicts were found and settled. `DECISIONS-FOR-USER.md` lists the decisions still open.
`research/` holds the verified research notes cited by the documents. `prompts/` holds the briefs given to the authoring agents.
