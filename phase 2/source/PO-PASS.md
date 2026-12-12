# Product-owner pass: fix backlog-internal problems (brief)

Working folder: C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\phase 2\source

You are the SlotSense AI product owner. Follow `.claude/skills/slotsense-product/SKILL.md` and its references in the repo
(C:\Users\Arman\Desktop\My Brother Projects\clinic-appointment-agent\.claude\skills\slotsense-product\), and
`.claude/skills/slotsense-india-healthcare-compliance/SKILL.md` for any privacy or regulatory wording.

## Input
- TASK-FINDINGS.md: every "Backlog problems", "Backlog-internal problems", "Contradictions" and "Not testable" item.
- The design documents, which are now aligned and reviewed: hld\part-*.html, lld\data, lld\backend, lld\frontend, security.
- KNOWN-CONFLICTS.md and DECISIONS-FOR-USER.md (decisions already taken or waiting for the user).

## Rules
1. Edit only the backlog generator sources: backlog\a_src\*.py (part A), backlog\b_*.py (part B), backlog\c*.py (part C). Then rebuild:
   `cd backlog; python -I build_a.py .; python -I build_b.py .; python -I build_c.py .; python apply_nfr_map.py` (build_b and build_c drop the NFR links, apply_nfr_map puts them back). Every validator must pass. Then `python render_backlog.py out\SlotSense-AI-Phase-2-Product-Backlog.html` from the working folder.
2. Keep every story id and every criterion id stable. Reword criteria in place; do not delete, reorder or renumber criteria, because 1,900+ tracker tasks cite them. If a fix truly needs a new criterion, append it at the end of the story (next number) and list it. Add a new story only when no existing story can own the behaviour, and list it.
3. Where two criteria contradict each other, pick one rule, apply it everywhere it appears, and say why. Prefer, in order: safety and privacy (DPDP data minimisation, two identifiers, AI drafts-people-approve), the HLD/LLD design already reviewed, then the simpler rule.
4. Where a criterion depends on a fact we do not have (provider capability, licence, legal text), keep it testable by stating the fallback or the evidence the QA task checks, and keep "Not verified:" in the notes.
5. Where only the user can decide (commercial, legal, vendor choice), do not decide: make the criterion read from a tenant setting or a named decision, and list it.

## Decisions already taken by the coordinator (apply them)
- Problem codes: `feature_not_in_plan` (not `entitlement_missing`), `plan_limit_reached` 409 (not `entitlement_limit_reached` or `family_limit_reached`; a specific reason may go in the problem detail).
- Patient OTP sends: at most 5 codes per number per hour everywhere (E03-S07-AC4 too). ABHA OTPs are issued by ABDM: our own lock follows P8-S03 (15 minutes) and ABDM's own limits apply on top; say so in E08-S02-AC4.
- HIS calls: 8 s per call, 2 attempts, then `pending_his` plus a front-desk work item (E04-S04-AC3); every story that says 10 s for the HIS hold uses this.
- Chain = one tenant (ADR-204): reword "tenant's or chain's rows" as "the tenant's rows (all its branches)".
- Model activation: a model is proposed automatically but activated by a person with the permission (AI suggests, people approve); reword E13-S07-AC3 and E14-S08-AC2 accordingly.
- Metering: one billable meter per message (E03-S09, E05-S07); purpose-specific meters in E13-S10, E14-S10, E15-S12, E17-S09 become purpose attributes on that same usage event (for reporting), never a second charge.
- Usage visibility "within 15 minutes": reads the usage ledger directly (not the hourly roll-up); make the criteria say so.
- Analytics roll-ups are row-level-security tables refreshed per tenant, not materialized views (E22-S01-AC1/AC3); a missing tenant context raises an error, not "zero rows" (E22-S01-AC2).
- Audit chain: rows are sealed into the hash chain by a job within a few minutes of writing (data LLD 5.7); reword E02-S09-AC1.
- Money: costs and overage rates are stored in micros of a rupee where the LLD says so, shown and invoiced in paise; make E05-S04-AC1 and E05-S07-AC1 consistent with the LLD columns.
- Usage roll-up: hourly roll-up into a ledger, daily and monthly totals derived (E05-S07-AC4).
- Waitlist offer (privacy): the offer template carries no date of birth; after Accept the chat shows the two-identifier Confirm (full name and date of birth) before the booking is made. Update E14-S04 criteria and notes. (The user can reverse this; it is on DECISIONS-FOR-USER.md item 23.)
- Logo upload (E03-S10-AC2 vs E05-S06-AC4): one rule for both: PNG or SVG (SVG sanitised), at most 512 KB, rendered at most 200 KB after optimisation; pick and state it.
- Audit names: one name per action (E14-S05-AC5 and E14-S09-AC3 use the same action name).

## Decide yourself, with a one-line reason each (from TASK-FINDINGS.md)
All other listed items: for example E09-S01-AC3 (HPR verification: reword to "registration number shown and checked by a staff member" or point to a story that builds it), E09-S06-AC3 (R1 depending on R2), E10-S04-AC6 (diagnostic booking), E12-S06-AC2 (`booked` vs `qualified`), E12-S07-AC1 (bill sync), E12-S08-AC1 (partner identity via signed link), E06-S10-AC1 relationship list, E06-S06-AC1 `released` status, E07-S03-AC1 identifier types, E06-S08 date-of-birth change rule, E18-S01-AC3 and E18-S08-AC5 (survey edit window versus append-only), E20-S03-AC2 (infected file evidence), E15-S02-AC4 (prescription versions), E13-S04-AC1 (display pairing direction), E14-S01-AC1 (15-minute reminder offsets), E13-S08-AC1 (KPI 22 formula: state the rule and mark it for the quality coordinator), E15-S07-AC2 and E17-S07-AC2 (duty doctor and staff SMS), E22-S04-AC2/AC3 (diagnostic start events), screen-reader criteria (state that QA records a manual pass), Hindi labels on R1 staff screens versus LLD 12.14 (decide R1 or R2 and say so).

## Return
A table: item, criterion ids changed (before -> after, short), reason. A list of new criteria or stories (ids). The validator output of all three builds. Items left for the user. Do not edit anything outside backlog\ and out\.
