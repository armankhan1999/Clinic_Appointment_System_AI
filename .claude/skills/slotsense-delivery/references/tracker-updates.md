# Updating the task tracker and committing

The tracker is `phase 2/SlotSense-AI-Phase-2-Task-Tracker.html`, rendered by
`phase 2/source/render_tracker.py` from the task JSON (`phase 2/source/tracker/tasks-*.json`) and the
backlog JSON. Its inline script recomputes the progress counts from the status pills when the page loads,
so you only edit three things by hand: the status pill, the "Updated / commit" cell, and the change log.

## Regenerating keeps your edits

When tasks change, the coordinator (or you, if the user asks) regenerates the page. The script reads the
existing page first and keeps every row's status cell, its "Updated / commit" cell and the whole change
log (`render_tracker.py:161-168`, pattern `ROW_RE` at `:26`, `LOG_RE` at `:27`).

```powershell
# from the repo root; the argument is the page to read statuses from and to write
python "phase 2/source/render_tracker.py" "phase 2/SlotSense-AI-Phase-2-Task-Tracker.html"
```

Without an argument the script reads and writes `phase 2/source/out/SlotSense-AI-Phase-2-Task-Tracker.html`
(`render_tracker.py:14`), not the published page, so pass the path above. The status is kept only if the
row still matches `ROW_RE`: keep `<td class="st">...</td><td>...</td></tr>` exactly in that form, with
no whitespace or extra cell between `</td>` and `<td>`, and keep the change log inside the first `<tbody>`
of `<section id="s4">`.

## The task row

Each task is one row (structure from `render_tracker.py:194-203`):

```html
<tr id="E07-S03-T02" data-task data-epic="E07" data-release="R1" data-layer="BE"
    data-agent="slotsense-backend-engineer" data-hours="4">
  <td class="id">E07-S03-T02</td>
  ... story, layer, what to build, agent, hours, depends on ...
  <td class="st"><span class="pill todo">To do</span></td><td>-</td></tr>
```

Never change the `id`, the `data-*` attributes, the task text or the column order: a regeneration
overwrites them from the task JSON anyway. New work is added to the backlog first, then to the task JSON
with the next free task number, then the page is regenerated (the coordinator's job unless the user asks
you).

## Status values

The class and the text must match exactly; the progress script reads the class.

| Class | Text | Use when |
|---|---|---|
| `todo` | To do | Not started |
| `doing` | In progress | You started (set this when you begin step 4) |
| `review` | In review | Built and tested, waiting for a review task or for a check that could not run |
| `blocked` | Blocked | Cannot continue; the change log says why |
| `done` | Done | Every check in the definition of done passed in this session |

Example, finishing a task:

```html
<td class="st"><span class="pill done">Done</span></td><td>14 December 2026<br><code>3f2c1ab</code></td></tr>
```

The "Updated / commit" cell holds the date (day, full month name, year, the format of the tracker's own
change log) and the short hash of the commit that delivered the task. Before a commit exists, write only
the date.

## The change log

Section 4 of the tracker has a table with columns Date, Tasks, Change, Evidence or blocker. Append one row
per update, newest at the bottom:

```html
<tr><td>14 December 2026</td><td>E07-S03-T02</td><td>In progress to Done: two-identifier check on staff booking</td><td><code>uv run pytest -q</code>: 418 passed; Playwright booking.spec.ts passed; commit <code>3f2c1ab</code></td></tr>
<tr><td>14 December 2026</td><td>E07-S03-T03</td><td>In progress to Blocked</td><td>Waiting for the error code for an unmatched date of birth in LLD section 11 (asked the solution architect)</td></tr>
```

Never put personal data, secrets or real patient values in the tracker.

## Checking the edit

After editing, confirm the HTML still parses and the row changed as intended. A minimal check:

```powershell
python -c "import html.parser,sys; p=html.parser.HTMLParser(); p.feed(open(sys.argv[1],encoding='utf-8').read()); print('parsed')" "phase 2/SlotSense-AI-Phase-2-Task-Tracker.html"
```

Then open the file in a browser (or Playwright) once and check that the counts in section 1 moved.

## Commits

- Branch: `dev` (or a short branch merged into `dev`). Never commit to, merge into or push `main`. Push
  `dev` only when the user asks.
- Format: Conventional Commits (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`), with a scope
  when it helps (`feat(scheduling): ...`). The body says why when it is not obvious and lists the tasks:
  `Tasks: E07-S03-T01, E07-S03-T02`.
- End the message with the Co-Authored-By trailer given in the session's attribution instructions
  (on 12 December 2026 that was `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`). Use the
  current session's line, not a copied one.
- Two commits per task keep the hash honest: first the code, tests and docs; then the tracker update that
  quotes the first commit's hash (`docs(tracker): mark E07-S03-T02 done`). Do not amend to insert a hash.
- Never use `--no-verify` or skip signing. If a hook fails, fix the cause.
- Never chain `git commit` and `git merge` across heredoc lines: if the commit is skipped, the following
  lines still run.
- Do not commit secrets, `.env`, credential files, logs or test artefacts (`test-results/`,
  `playwright-report/`). Check `git status` before committing.
