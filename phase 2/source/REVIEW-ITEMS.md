# Items for the cross-document consistency review (collected by the coordinator, 12 Dec 2026)

Rule: the backlog's acceptance criteria win on behaviour; the HLD wins on architecture; LLD section owners: 1-5 data, 6-11 backend, 12-13 frontend. Fix design documents in place. Report backlog-internal problems instead of editing the backlog.

## Backend LLD (lld\backend)
1. part-02.html (6.4, around line 90): "a forgotten context returns no rows" contradicts data LLD 2.4, which owns the rule: `clinic.current_tenant_id()` raises SQLSTATE 42501 when no tenant is set. Make 6.4 say it raises.
2. part-04.html (7.2, around line 23): "Patient: 15 min idle, 2 h absolute" -> 30 min idle (P8-S03-AC3), 2 h absolute.
3. part-04.html (around line 28): plan gate returns 403 `ENTITLEMENT_REQUIRED` -> `FEATURE_NOT_IN_PLAN` (backlog `feature_not_in_plan`, E01-S02-AC5). BE-32 is approved: codes are UPPER_SNAKE on the wire, as Phase 1 does (apps/backend/src/clinic/domain/results.py:6-14). Make 11.1 (part-27/28) map every backlog code to its wire spelling, with no second name for the same condition.
4. Rate-limit class O (OTP sends): "3 codes per phone per 15 minutes" -> at most 5 codes per number per hour; 3 wrong attempts per code, then a 15-minute block (P8-S03-AC2, E03-S07-AC4, E11-S03, E15-S04). Also fix the note in part-26 that discusses it.
5. BE-21 is approved: the WhatsApp Flows data endpoint is served by `api`, not `gateway`. Update 6.8 (part-03, the gateway row) and 7.6.
6. Payment status poller every 15 minutes (E19-S03-AC7) everywhere in section 8 and 10.
## Data LLD (lld\data), if agent A has not already fixed them
7. `unrouted_webhooks`: no payload body is stored (P2-S03-AC2).
8. `message_templates`: allow the marketing category (E03-S04-AC4).
9. `calls.provider`: the allowed list is too narrow for the telephony providers in backend 10.6.
10. Missing columns: `messages.fallback_of_message_id`, `channel_accounts.flows_private_key_ct`.
11. Naming: backend sections 6-7 use `slot_holds` and `person_identifiers`; the data LLD has anchors for `slot_holds`, `person_identifiers` and `patient_identifiers`. Make one identifiers table the owner, and make every LLD part use that one name.
12. Already sent to data agent A: `agent_runs` turn-dedupe key; `ai_usage` cost in paise plus price-table version; `knowledge_chunks` dimension for text-embedding-005 (768), embedding model id per row, branch and department scope; no database role for the voice-agent; `job_runs` unique (job, tenant, window_start); `scheduled_jobs.job_kind` aligned to backend section 8. Verify they landed.
## Frontend LLD (lld\frontend)
13. 13.9 (HIS hold-and-confirm sequence) uses appointment statuses that are not in the data enum. Use the data enum exactly.
14. 13.5 voice: the failure table now says 30 s and 30 s (E11-S04-AC3, E11-S05-AC2); check the diagram and steps text for any 20 s or 45 s left.
15. Step-up problem code: use `STEP_UP_REQUIRED` (backlog `step_up_required`, P3-S09), not `REAUTH_REQUIRED`.
16. BE-24 (web chat authenticates with an `X-Chat-Token` header, not a cookie): make the frontend web-chat design match, with the token short-lived, held in memory, bound to tenant and widget origin.
## Security architecture (security)
17. notes-a.json / meta.json mark the TRAI Third Amendment text as not verified, but C:\Users\Arman\Desktop\My Brother Projects\research_notes\Hospital SaaS phase 2 additions\voice_ai_receptionist.md says it was read from the PDF text. Check that file and update the not-verified list.
## Whole set
18. Scan HLD, LLD and security for any value that contradicts the backlog: OTP, sessions, step-up window, presigned URL, operator grant, dormant accounts, waitlist, late payment, refunds, voice latency and timeouts, HIS timeouts, webhook ack times, pollers, retention periods, rate limits, problem codes, 404 versus 403.

## Update after data LLD agent A finished (section 3: 208 tables, 17 alias anchors in 3.18)
- Items 7, 11 and 12 are DONE in section 3 (`unrouted_webhooks` stores nothing about the sender; `slot_holds` added with a trigger pair; `person_identifiers` is canonical and `patient_identifiers` is an alias; the six backend fixes landed). Check 8, 9 and 10 (marketing templates, `calls.provider`, the two missing columns) and fix in section 3 if still open.
19. Alias names: backend and frontend LLD still use alias names (persons, agent_checkpoints, mpi_match_candidates, role_assignments, staff_memberships, tenant_settings, tenant_texts, kb_documents, kb_document_versions, fee_items, voice_calls, prescription_items, connector_runs, consent_events, outbox, patient_identifiers, integration_dead_letters). Replace them with the canonical names from lld\data\notes-a.json (`aliases`) in text and links; keep the alias anchors in 3.18 for safety.
20. Frontend 13.9: replace statuses `confirming` and `failed` with the data enum: `confirming` = `pending_his` with `his_sync_status = 'confirm_requested'`; `failed` = `his_rejected`. Final appointment statuses: occupying `pending_payment`, `pending_his`, `booked`, `booked_pay_at_counter`; not occupying `completed`, `no_show`, `cancelled`, `hold_expired`, `his_rejected`.
21. Backend `his_sync_status` values: `hold_requested`, `held`, `confirm_requested`, `confirmed`, `release_pending`, `released`, `failed` (data section 3).
22. Erasure escalation: the frontend's day-75 escalation must follow the backlog's reminders at 20, 60 and 80 days (E02-S04-AC3).
23. DONE: backlog P4-S08-AC2 now names both stores (`reminders` and `scheduled_jobs`); the design stands.
24. HLD 8.8 says `audit_log`, `webhook_inbox` and `outbox_events` are partitioned; data section 3 partitions only `messages` (DATA-A-08, with reasons). Make the HLD say what section 3 decided, or flag it if the HLD owner should decide.

## Update after data LLD agent B finished (sections 4-5)
25. SECURITY: section 3 stores `account_holders.phone` and `patients.phone` in plain text. E06-S01-AC4 and HLD 8.4 require encryption plus a blind index: use `phone_ct`, `phone_bidx`, `phone_last4` (DATA-B proposal) in section 3, and make sections 4-5, backend and frontend refer to them. Check the same for any other contact identifier (email, ABHA number, UHID) against HLD 8.4 and data 5.5-5.6.
26. Consent backfill: `ck_notice_versions_published` and `ck_consent_records_staff` block the honest 0012 backfill of Phase 1 consents (no approver, no staff actor). Add an explicit exception for migrated rows (for example `source = 'phase1_migration'`), documented and audited.
27. Retention job time: backlog says 02:00 IST; backend `retention.apply` says 01:00 local. Use the backlog's time.
28. Audit chain: backend seals once a day; data 5.7 proposes a per-minute sealer job `audit.chain` with the daily S3 anchor at 00:30 IST. Check the backlog (E02 audit export, NFR-OBS-5) and make backend section 8 and data 5.7 agree.
29. HLD: webhook event IDs kept 1 year versus section 3 deleting inbox rows after 90 days (dedupe must cover Meta's 7-day retries: at least 8 days). Make the HLD match section 3 and 5.1.
30. P2-S04-AC3 makes `patients.phone` unique per tenant; with family booking (E06) dependants share an account holder's phone. Check sections 3-4 keep that uniqueness only where it is right (account holders), and report if the backlog criterion itself needs changing.
31. DONE: backlog P2-S04-AC4 now covers every slot-occupying status (`booked` at R0, widened by 0018).
## Generated files: edit sources, not outputs
- lld\data\part-03..19 are generated by lld\data\src\render_s3.py from its data files; edit those and re-run it (then lld\data\src\write_meta.py for meta.json).
- security\part-01..19 come from security\src-a\gen.py; part-20 onward from security\src-b\build_b.py and build_meta.py.
- Backlog JSON comes from backlog\build_a.py, build_b.py, build_c.py and apply_nfr_map.py; do not edit the backlog in this review.
- HLD, lld\backend and lld\frontend parts are hand-written HTML: edit them directly.
