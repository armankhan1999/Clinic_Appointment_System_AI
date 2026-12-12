# LLD gap fill (brief)

Working folder: C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source

The six task-breakdown parts (tracker\tasks-t1.json ... tasks-t6.json, 2,083 tasks) use names the LLD does not define yet.
Your job: make the LLD define every one of them, or name the existing LLD equivalent so the tasks can be renamed.

## Inputs
- TASK-FINDINGS.md: every "Names not yet in the LLD" / "Names not in the LLD" list (t1-t6), plus tracker\src_t5\gaps.py (t5's full list).
- tracker\tasks-*.json: search a name to see the task that needs it (its `detail` says why).
- The backlog (backlog\part-a.json, part-b.json, part-c.json): the acceptance criteria are the requirement.
- The current LLD: lld\data (generated sections 3: edit lld\data\src\ctx-*.txt and re-run render_s3.py, write_notes_a.py, write_meta.py; sections 1-2, 4-5 are hand-written), lld\backend (hand-written), lld\frontend (hand-written).
- Skills to follow: C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\.claude\skills\ (slotsense-database, slotsense-backend-standards, slotsense-multitenancy, slotsense-security, slotsense-frontend-engineering).

## Rules
1. For each name: if the LLD already has an equivalent (same meaning, different name), do not add a duplicate; record `task name -> LLD name` in your report. Otherwise add it to the right place, fully specified the way neighbouring entries are (tables: columns, types, keys, tenant FK, RLS template, retention and PII class, owner context, revision; endpoints: method, path, purpose, caller and scope, entitlement, idempotency, rate-limit class, problem codes; routes: app, path, who, data, notes).
2. Every new tenant table follows the tenancy rules (tenant_id, FORCE RLS, composite tenant FKs). New personal-data columns get a PII class, the encryption rule (phones and emails on the patient side: `_ct` + `_bidx`), a retention class and a line in the erasure cascade (data 5.3).
3. Every new table or column belongs to a migration revision in data 4.6 (state which), and R0 stories that need tables now scheduled later (t1 list) move those tables into an R0 revision.
4. Keep ids and anchors stable; add, do not renumber. Mark guesses "Proposed" and unknown facts "Not verified".
5. Do not edit the backlog, the tracker, the HLD, the security architecture or anything under .claude. Do not run git. Do not use Temp or scratchpad folders.
6. Run your folder's checks at the end, and `python assemble_doc.py lld` then `python check_html.py out\*.html` from the working folder.

## Return
Counts added (tables, columns, endpoints, codes, events, jobs, routes), the rename list (task name -> LLD name), anything you decided not to add and why, and the check output.
