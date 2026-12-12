# Task update pass (brief for each task author, parts t1-t6)

Working folder: C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source
Edit only your own generator (tracker\src_<part>\) and rebuild your tracker\tasks-<part>.json; run your validator until it is clean.

## 1. Backlog changes
tracker\PO-CHANGES.md lists every criterion the product-owner pass reworded (275 entries; one new criterion E14-S04-AC7). For each one in your epics, update the task `title`, `detail`, `acs` and the QA task so the tasks build and test the criterion as it now reads. Key settled rules: problem codes UPPER_SNAKE on the wire (`FEATURE_NOT_IN_PLAN` 403, `PLAN_LIMIT_REACHED` 409 with a reason, `STEP_UP_REQUIRED` 401, `SEGREGATION_OF_DUTIES` 403); HIS calls 8 s per attempt x 2 then `pending_his` + front-desk work item; models are activated by a person; one billable usage event per message with a purpose attribute; usage within 15 minutes reads the ledger; analytics roll-ups are RLS tables; audit chain sealed by a job within minutes; waitlist offer has no date of birth and the Confirm follows Accept within `waitlist.confirm_hold_minutes`; Hindi on staff screens is R2 (patient text English and Hindi from R1); screen-reader checks are a manual QA pass per release; prescription corrections cancel and re-issue.

## 2. Cross-part dependencies (the tracker currently has 29 cycles)
All six task files exist. Replace every dependency on a story id from another part (for example `P2-S03`) with the exact task id(s) your task needs from that part's tracker\tasks-*.json (usually the task that creates the table, port or endpoint). Keep a story id only when your task truly needs every task of that story. Never depend on a later release. Then check the whole graph: from the working folder run `python render_tracker.py out\SlotSense-AI-Phase-2-Task-Tracker.html`; it lists every cycle and unresolved dependency across all parts. Fix the ones that involve your tasks. Other authors are doing the same at the same time, so re-run it at the end.

## 3. Rules
- Never renumber or delete an existing task id (other parts depend on them). Add new tasks at the end of a story with the next number.
- Do not edit other parts' files, the backlog or the LLD. Do not run git. Do not use Temp or scratchpad folders.
- Renames from the LLD gap fill (route, table and endpoint names) come in a later message; apply RENAMES.md entries that already exist for your tasks now.

## Return
Tasks changed and added (ids), dependencies narrowed (count), the render_tracker output lines that mention your tasks (should be none), and your validator result.
