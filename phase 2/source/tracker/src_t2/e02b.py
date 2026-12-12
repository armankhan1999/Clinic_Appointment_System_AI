"""E02 Privacy, security and compliance centre: stories S07-S12."""
from common import (AIE, BE, COMP, DBA, FEE, UI, SECE, EP, EV, P, T, Story, ref)

CMP = "apps/backend/src/clinic/compliance"
AST = "apps/backend/src/clinic/assistant"
IDN = "apps/backend/src/clinic/identity"

# ---------------------------------------------------------------- E02-S07
s = Story("E02-S07", sec="erasure of personal data from AI memory, traces and recordings", doc=None)
be = s.t("BE", BE, 6, "Run non-database erasure steps with retries, a 24-hour alert and a certificate hold",
    f"`{CMP}/app/erasure_steps.py`: step runners `checkpoints`, `vectors`, `traces`, `eval_cases`, `recordings`, `transcripts` and `cache` on the "
    f"`erasure` queue, each idempotent and recording evidence on {T('erasure_steps')}; a failing store is retried with jittered backoff, the request "
    f"stays `in_progress`, an alert fires after 24 hours, and the certificate (E02-S06) is refused until every step is verified (AC6). Emits "
    f"{EV('erasure.step_completed')}. Done when: AC6 passes in `apps/backend/tests/integration/compliance/test_erasure_steps.py` with a store fake "
    f"that fails then recovers.", acs=[6], deps=[ref("E02-S06", "be")], tag="be")
ck = s.t("AI", AIE, 6, "Delete the patient's LangGraph checkpoints and derived vectors and summaries",
    f"`{AST}/infra/erasure.py`: delete every thread `<tenant_id>:<conversation_id>` of the patient's conversations from "
    f"{T('agent_state.checkpoints', 'agent_state.checkpoint_blobs', 'agent_state.checkpoint_writes')} and verify a lookup by thread id returns none "
    f"(AC1); delete {T('interaction_summaries')} and any {T('knowledge_chunks')} or {T('knowledge_gaps')} rows whose source reference is one of "
    f"those conversations, then verify a search by the patient's pseudonym returns 0 chunks (AC2). Done when: AC1 and AC2 pass in "
    f"`apps/backend/tests/integration/assistant/test_erasure_ai_stores.py`.", acs=[1, 2], deps=[be, "E10-S01-T01", "E10-S04-T01"], tag="ck")
tr = s.t("AI", AIE, 4, "Delete Langfuse traces and evaluation examples sourced from the patient",
    f"Call P6-S04-T04's deletion routine for traces tagged with the patient's hashed conversation ids and confirm a follow-up query finds none (AC3); "
    f"remove {T('eval_cases')} rows sourced from those conversations and bump the regression set's version (AC4, P6-S06). Done when: AC3 and AC4 "
    f"pass against the staging Langfuse and the test database.", acs=[3, 4], deps=[be, "P6-S04-T04", "P6-S06-T04"], tag="tr")
rec = s.t("BE", BE, 3, "Delete call recordings, transcripts and Valkey cache keys for the patient",
    f"Delete recording objects under the tenant's S3 prefix and transcript columns on {T('calls')} for the patient's calls, and the tenant-namespaced "
    f"Valkey keys for the patient, then verify each (AC5). Calls exist from revision 0015 (R1) and fill when the voice receptionist ships (E11, R2), "
    f"so R1 proves the step on seeded rows. Done when: AC5 passes with seeded calls and cache keys.", acs=[5], deps=[be], tag="rec")
s.t("SEC", SECE, 4, "Review AI-store erasure for completeness and tenant scoping",
    "Check thread ids and cache keys are tenant-namespaced, that deletion calls cannot target another tenant, that Langfuse masking left no raw "
    "identifiers to miss, and that no AI store is missing from the step list. Verifies CTL-43, CTL-18 and CTL-54. Done when: findings fixed with tests.",
    acs=[1, 2, 3, 5], deps=[ck, tr, rec])
s.qa(6, "Automate: AC1 checkpoint lookup empty; AC2 pseudonym search returns 0 chunks; AC3 Langfuse query empty; AC4 eval cases removed and set "
    "version increased; AC5 recordings, transcripts and cache keys gone; AC6 Langfuse down: retries, `in_progress`, alert after 24 h on a fake clock, "
    "no certificate. Done when: all six criteria pass in CI.", deps=[ck, tr, rec])

# ---------------------------------------------------------------- E02-S08
s = Story("E02-S08", sec="personal-data breach handling and regulator reporting",
          doc="breach endpoints and the ops platform-breach endpoint")
fmt = s.t("DOC", COMP, 2, "Confirm the CERT-In and Data Protection Board report fields before drafts are built",
    "Record the current CERT-In incident report fields and the DPDP Rules r.7 Board intimation and 72-hour report contents in "
    "`docs/compliance/breach-reporting.md`, with sources; where a format is still Not verified, list the plain fields the drafts will use. "
    "Done when: the field list is approved by the product owner.", acs=[4], tag="fmt")
db = s.t("DB", DBA, 4, "Create breach records with clock, filing and closure fields",
    f"Revision 0022: {T('breach_incidents')} (aware_at, CERT-In and Board due times, filings with time, reference and filer, cause, actions with "
    f"owners, DPO approval, status) and link to {T('platform.security_incidents')} (p004) for processor-side breaches; RLS T1 with FORCE. "
    f"Done when: the revision round-trips.", acs=[1, 5, 6], deps=[ref("E02-S01", "db")], tag="db")
be = s.t("BE", BE, 8, "Open breaches with 6-hour and 72-hour clocks, alerts before each deadline, filings and controlled closure",
    f"`{CMP}/app/breaches.py`: {EP('POST /api/v1/breaches', 'PATCH /api/v1/breaches/{breach_id}', 'POST /api/v1/breaches/{breach_id}/notifications', 'GET /api/v1/breaches')} "
    f"open a breach from a P5-S06 incident (consuming P5-S06-T03's `incident.possible_breach_flagged` with the time noticed) or by hand with the awareness time and start both clocks in calendar hours (AC1); {T('scheduled_jobs')} "
    f"timers alert the DPO, security lead and chain admin by email and SMS at 4 and 5 hours without a CERT-In filing and at 48 and 66 hours "
    f"without a Board filing (AC2); recording a filing stores time, reference and filer and stops that clock (AC5); closing needs a cause, actions "
    f"with owners and DPO approval, and every change is audited (AC6). Emits {EV('breach.opened')}. Done when: AC1, AC2, AC5 and AC6 pass in "
    f"`apps/backend/tests/integration/compliance/test_breaches.py` with a controllable clock.",
    acs=[1, 2, 5, 6], deps=[db, "P4-S08-T02", "P4-S07-T01", "P5-S06-T03"], tag="be")
plat = s.t("BE", BE, 6, "Fan a processor-side breach out to each affected tenant within 6 hours",
    f"{EP('POST /api/ops/v1/security-incidents')} (ops API, two operators) opens a {T('platform.security_incidents')} row and creates one breach row "
    f"per affected tenant with that tenant's affected-patient count only; each tenant's DPO is notified within 6 hours (Proposed, NFR-PRIV-4) and "
    f"sees only its own record (AC3). Done when: AC3 passes for tenants A and B in `apps/backend/tests/integration/compliance/test_platform_breach.py`.",
    acs=[3], deps=[be, "P3-S08-T03"], tag="plat")
dr = s.t("BE", BE, 4, "Draft CERT-In, Board and patient notices from entered facts, sent only after approval",
    f"`{CMP}/app/breach_drafts.py`: from time, systems, data categories, affected count and actions, render a CERT-In draft, a Board draft and patient "
    f"notices in each patient's language from approved {T('translation_strings')}; nothing is filed or sent until a person approves, and the approval "
    f"is audited (AC4). Done when: AC4 passes, including a send attempt before approval being refused.", acs=[4], deps=[be, fmt], tag="dr")
fe = s.t("FE", FEE, 3, "Add breach client with server-time clocks",
    "Client and schemas for breach endpoints; countdowns computed from server times in the response, never the PC clock. Done when: Vitest covers "
    "clock rendering and the filing mutation.", acs=[1, 5], deps=[dr], tag="fe")
ui = s.t("FE", UI, 8, "Build the breach console with clocks, facts, drafts and closure",
    "`apps/web/app/(staff)/compliance/breaches/page.tsx` and a detail view: two clocks with text status, the facts form, draft review with "
    "approve, filing record per regulator, closure checklist with owners. Done when: each state renders and passes axe.",
    acs=[1, 4, 5, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review breach handling for tenant separation and approval controls",
    "Check that a platform breach never shows one tenant another's data, that drafts cannot be sent without approval, and that clocks cannot be "
    "reset by editing the awareness time without audit. Verifies CTL-69, CTL-57 and CTL-15. Done when: findings fixed with tests.",
    acs=[3, 4, 6], deps=[plat, dr])
s.t("DOC", BE, 2, "Document breach endpoints and link the incident runbook",
    "Breach endpoints and the ops platform-breach endpoint in `docs/api/staff-api.md`, with a link from the P7-S09 incident-response runbook. "
    "Done when: documented.", acs=[1, 3], deps=[plat])
s.qa(6, "Automate: AC1 both clocks from awareness time; AC2 four alert points by email and SMS on a fake clock; AC3 platform breach split per "
    "tenant within 6 h; AC4 drafts produced and nothing sent before approval; AC5 filing stops its clock; AC6 closure rules and audit. Backend in "
    "`apps/backend/tests/integration/compliance/`, Playwright `apps/web/tests/e2e/breaches.spec.ts`. Done when: all six criteria pass in CI.",
    deps=[plat, dr, ui])

# ---------------------------------------------------------------- E02-S09
s = Story("E02-S09", sec="tamper evidence of the audit trail", doc="audit export endpoint and the offline verifier")
db = s.t("DB", DBA, 6, "Create the per-tenant audit hash chain and daily anchors",
    f"Revision 0022: {T('audit_chain')} (chain_seq gapless per tenant, prev_hash, row_hash) beside {T('audit_log')}, whose append-only trigger stays; "
    f"platform revision p004: {T('platform.audit_anchors')}. RLS FORCE on the tenant table; sealing runs as `clinic_maintenance`. Done when: both "
    f"revisions round-trip and a runtime role cannot write {T('audit_chain')}.", acs=[1], deps=["P2-S04-T05"], tag="db")
seal = s.t("BE", BE, 8, "Seal audit rows into a per-tenant SHA-256 chain without slowing writers",
    f"`{CMP}/app/audit_chain.py`, job `audit.chain` every minute per tenant (data LLD 5.7): under `pg_try_advisory_xact_lock` on the tenant key, "
    f"chain unsealed rows older than 2 minutes in id order with row_hash = SHA-256(prev_hash || JCS(row)) (RFC 8785), prev_hash linking to the "
    f"tenant's previous row (AC1). Writers only insert, so 50 concurrent writes cannot fork the chain and insert overhead stays under 5 ms at p95 "
    f"(AC2); the chain sequence has no gap and every row is sealed within a few minutes of writing (AC1). "
    f"Done when: AC1 and AC2 pass in `apps/backend/tests/integration/compliance/test_audit_chain.py`, "
    f"AC2 with 50 concurrent writers and a timing assertion.", acs=[1, 2], deps=[db], tag="seal")
anc = s.t("BE", BE, 4, "Anchor each tenant's chain daily in S3 Object Lock and verify it",
    f"Job `audit.anchor` daily at 00:30 IST (Proposed; the sealer is `audit.chain`): write tenant id, date, last chain_seq, last row_hash and row count to the P5-S07 Object Lock "
    f"bucket and a {T('platform.audit_anchors')} row, then recompute the day's hashes and check completeness; a break alerts and opens a security "
    f"incident (AC3). Done when: AC3 passes against the staging bucket.", acs=[3], deps=[seal, "P5-S07-T01"], tag="anc")
exp = s.t("BE", BE, 6, "Export audit ranges with chain and anchors, plus a stand-alone verifier",
    f"{EP('POST /api/v1/compliance/audit/exports')} runs on the `exports` queue: newline-delimited canonical rows of the tenant only, including "
    f"platform-operator access rows (P3-S08), their chain entries and anchors, to S3; the export itself is audited (AC5); 1 million rows finish "
    f"within 10 minutes (Proposed) and download only inside a signed-in session (AC6). `tools/audit_verify.py` (standard library only, own JCS) "
    f"confirms chain and anchors and names the row when any byte changed (AC4). Done when: AC4-AC6 pass in "
    f"`apps/backend/tests/integration/compliance/test_audit_export.py`.", acs=[4, 5, 6], deps=[anc], tag="exp")
s.t("SEC", SECE, 4, "Run a tamper test and review the audit chain controls",
    "Change one byte of a sealed row with the trigger bypassed in staging and confirm the next verification fails naming the row; review sealer "
    "privileges, Object Lock mode and export access. Verifies CTL-57 and CTL-58. Done when: the tamper test is a scheduled staging check.",
    acs=[3, 4], deps=[exp])
s.t("DOC", BE, 2, "Document the audit export and how auditors run the verifier",
    "`docs/api/staff-api.md` for the export endpoint and a section in `docs/security/` describing the chain, anchors and `tools/audit_verify.py` "
    "usage. Done when: an auditor can follow it unaided.", acs=[4], deps=[exp])
s.qa(8, "Automate: AC1 recomputed hashes match, every row sealed within a few minutes with no sequence gap; AC2 50 concurrent writes with no fork or gap and p95 overhead under 5 ms; AC3 anchor object and "
    "row; AC4 verifier passes, then fails naming an altered row; AC5 only tenant A plus operator rows and the export audited; AC6 1-million-row export "
    "under 10 minutes in the nightly job and download refused without a session. Done when: all six criteria pass in CI.", deps=[exp])

# ---------------------------------------------------------------- E02-S10
s = Story("E02-S10", sec="evidence of DPA acceptance (staff identity and IP) and objection handling",
          doc="DPA text and sub-processor register content, plus acceptance and objection endpoints")
txt = s.t("DOC", COMP, 3, "Prepare the DPA v1 text with counsel and the sub-processor register content",
    "Collect counsel's DPA v1 text (legal content Not verified until counsel signs) and write the register rows (AWS, Supabase with 'Supabase "
    "platform logs are stored in the EU', Google Cloud Vertex AI, Meta WhatsApp, SMS and email providers) with purpose, data categories and location "
    "in `docs/compliance/sub-processors.md`, the seed source for the register. Done when: counsel's version and the rows are approved by the product "
    "owner.", acs=[2], tag="txt")
db = s.t("DB", DBA, 3, "Create DPA acceptances, the sub-processor register and tenant notices",
    f"Platform revision p004: {T('platform.dpa_acceptances', 'platform.sub_processors', 'platform.sub_processor_tenant_notices')} per data LLD 3.2, "
    f"seeded from the register content. Added although the story lists no DB layer, because the evidence needs tables. Done when: the revision "
    f"round-trips and tenant roles read only their own notices.", acs=[1, 2, 3], deps=[txt], tag="db")
be = s.t("BE", BE, 6, "Record DPA acceptance and ask admins to accept new versions at sign-in",
    f"`{CMP}/app/dpa.py`: {EP('POST /api/v1/dpa/acceptances', 'GET /api/v1/dpa/acceptances/{acceptance_id}/document')} store version, name, role, "
    f"time and IP and serve the accepted PDF by a short presigned URL (AC1); a new published version sets `dpa_acceptance_required` in "
    f"{EP('GET /api/v1/auth/me')} for tenant admins until they accept, and the previous version stays in force meanwhile (AC5); "
    f"{EP('GET /api/v1/sub-processors')} lists the register (AC2). Done when: AC1, AC2 and AC5 pass in "
    f"`apps/backend/tests/integration/compliance/test_dpa.py`.", acs=[1, 2, 5], deps=[db, "P3-S01-T04"], tag="be")
nt = s.t("BE", BE, 4, "Notify tenants 30 days before a new sub-processor and record objections",
    f"{EP('POST /api/ops/v1/sub-processors')} publishing a planned entry creates a {T('platform.sub_processor_tenant_notices')} row per tenant and "
    f"emails each DPO and chain admin 30 days before it starts (Proposed) with an 'Object' link (AC3). "
    f"{EP('POST /api/v1/sub-processors/{sub_processor_id}/objections')} records the objection, routes it to the account owner and sets a per-tenant "
    f"block that provider selection checks where an alternative exists (AC4). Done when: AC3 and AC4 pass in "
    f"`apps/backend/tests/integration/compliance/test_sub_processor_notices.py`.", acs=[3, 4], deps=[be], tag="nt")
fe = s.t("FE", FEE, 2, "Add DPA and register client with the sign-in acceptance gate",
    "Client for acceptance, document link, register and objections; a gate in the staff layout that routes admins with "
    "`dpa_acceptance_required` to the acceptance screen. Done when: Vitest covers the gate.", acs=[1, 5], deps=[nt], tag="fe")
ui = s.t("FE", UI, 6, "Build the DPA acceptance screen and the sub-processor register page",
    "Acceptance screen (version, text, accept) used in onboarding and at sign-in; register table with purpose, data categories and location, "
    "and 'Object' on planned entries, on routes `/compliance/dpa` (`apps/web/app/(staff)/compliance/dpa/page.tsx`) and `/compliance/sub-processors` (`apps/web/app/(staff)/compliance/sub-processors/page.tsx`). Done when: both render and pass axe.",
    acs=[1, 2, 3, 4], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review acceptance evidence and objection routing",
    "Check that acceptance rows cannot be forged or edited, that IP comes from the trusted proxy header only, and that objections are tenant-bound. "
    "Verifies CTL-72 and CTL-57. Done when: findings fixed with tests.", acs=[1, 4], deps=[nt])
s.qa(6, "Automate: AC1 acceptance fields and PDF link; AC2 register rows including the Supabase EU logs entry; AC3 30-day notice emails with "
    "Object; AC4 objection recorded and routed and the block set; AC5 v2 published, admin asked at next sign-in and v1 in force until then. "
    "Done when: all five criteria pass in CI.", deps=[nt, ui])

# ---------------------------------------------------------------- E02-S11
s = Story("E02-S11", sec="AI redaction of identifiers and regex denial-of-service",
          doc="privacy-shield and identifier-pattern endpoints (tenant setting)")
db = s.t("DB", DBA, 3, "Create daily redaction counts beside the tenant identifier patterns",
    f"Revision 0022: {T('redaction_counts')} per data LLD 3.15 (counts only, never values), RLS T1 with FORCE; {T('tenant_identifier_patterns')} "
    f"is created by P6-S03-T04 (born final there if 0022 has not shipped), so this revision adds only the approval columns E02-S11 needs if they "
    f"are missing. Added although the story lists no DB layer. Done when: the revision round-trips.",
    acs=[1, 2], deps=["P2-S04-T05", "P6-S03-T04"], tag="db")
ai = s.t("AI", AIE, 6, "Test and approve tenant patterns, then let P6-S03's loader apply them within 60 seconds for that tenant only",
    f"`{AST}/guards/pattern_validation.py`: a new pattern is tested against its 3 matching and 3 non-matching samples and the tenant's redaction "
    f"test set before approval (AC2); patterns failing samples or the complexity check (nested quantifiers refused; each sample run under a time "
    f"budget in a separate process) are refused (AC3); approval emits `redaction.patterns_changed`, and P6-S03-T04's per-tenant loader applies the "
    f"pattern within 60 s to that tenant only, so tenant A's pattern is never applied to tenant B (AC4). The loader itself is not rebuilt here. "
    f"Done when: AC2-AC4 pass in `apps/backend/tests/integration/assistant/test_tenant_patterns.py`.",
    acs=[2, 3, 4], deps=[db, "P6-S03-T04"], tag="ai")
cnt = s.t("AI", AIE, 3, "Count redactions and failures per entity type per day",
    f"The redaction step increments per-tenant counters by entity type and surface, flushed daily into {T('redaction_counts')}; redaction failures "
    f"(P6-S03 `redaction_failed`) counted too; values are never stored (AC1). Done when: counts match a seeded set of messages.",
    acs=[1], deps=[ai], tag="cnt")
be = s.t("BE", BE, 4, "Serve the privacy shield and the pattern API with validation and audit",
    f"{EP('GET /api/v1/privacy-shield', 'GET /api/v1/identifier-patterns', 'POST /api/v1/identifier-patterns', 'POST /api/v1/identifier-patterns/{pattern_id}/approve')}: "
    f"last-30-day counts per entity type and failures for the tenant only (AC1); 422 {P('pattern_invalid')} or {P('pattern_too_complex')} from the "
    f"AI validation (AC3); every pattern change audited (AC5). Done when: AC1, AC3 and AC5 pass in "
    f"`apps/backend/tests/integration/compliance/test_privacy_shield.py`.", acs=[1, 3, 5], deps=[cnt], tag="be")
fe = s.t("FE", FEE, 2, "Add privacy shield and pattern client",
    "Client and schemas; field-level mapping of the two pattern codes. Done when: Vitest covers the mappings.", acs=[3], deps=[be], tag="fe")
ui = s.t("FE", UI, 6, "Build the privacy shield view and the pattern form with samples",
    "On `/compliance/privacy-shield` (`apps/web/app/(staff)/compliance/privacy-shield/page.tsx`): counts per entity type as a chart with a table alternative, failures, and a pattern form with three "
    "matching and three non-matching samples and the test result. Done when: renders and passes axe.", acs=[1, 2, 3], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review custom patterns for ReDoS, isolation and value leakage",
    "Fuzz patterns for catastrophic backtracking, confirm the time budget kills runaway matches, check per-tenant isolation in the recogniser "
    "cache, and that counts expose no values. Verifies CTL-46 and CTL-21. Done when: findings fixed with tests.", acs=[3, 4], deps=[be])
s.t("DOC", BE, 1, "Document the privacy shield and identifier-pattern endpoints",
    "Endpoints, sample rules and both problem codes in `docs/api/staff-api.md`. Done when: documented.", acs=[2, 3], deps=[be])
s.qa(6, "Automate: AC1 counts per type for 30 days, tenant only, no values; AC2 `SH-12345678` pattern live within 60 s; AC3 both 422 codes; AC4 "
    "tenant B messages unaffected; AC5 audit rows. Done when: all five criteria pass in CI.", deps=[be, ui])

# ---------------------------------------------------------------- E02-S12
s = Story("E02-S12", sec="staff identity, roles and session revocation", doc="access-review endpoints")
be = s.t("BE", BE, 4, "Open quarterly access reviews per branch scope with operator grants for the DPO",
    f"`{IDN}/app/access_reviews.py` and a quarterly job: one {T('access_reviews')} per branch scope (and tenant-wide roles) with "
    f"{T('access_review_items')} listing each staff member's roles, scopes, last sign-in and MFA status; the DPO's view also lists the quarter's "
    f"{T('platform.operator_access_grants')} for the tenant (AC1). {EP('GET /api/v1/access-reviews', 'GET /api/v1/access-reviews/{review_id}')}. "
    f"Done when: AC1 passes in `apps/backend/tests/integration/identity/test_access_reviews.py`.", acs=[1], deps=["P3-S05-T02", "P3-S08-T04", "P3-S01-T03"], tag="be")
be2 = s.t("BE", BE, 4, "Apply revocations at once, chase overdue items and keep attestations",
    f"{EP('POST /api/v1/access-reviews/{review_id}/items/{item_id}/decision', 'POST /api/v1/access-reviews/{review_id}/attest')}: a revoke deactivates "
    f"the membership and revokes sessions within 60 s through P3-S07's path, emitting {EV('session.revoked')} (AC2); a {T('scheduled_jobs')} timer "
    f"alerts the chain admin and DPO when items are unreviewed after 14 days (Proposed) (AC3); closing stores each reviewer's attestation with the "
    f"approved list as evidence, for P7-S07 to collect later (AC4). Done when: AC2-AC4 pass in the same test module.",
    acs=[2, 3, 4], deps=[be, "P3-S07-T01"], tag="be2")
fe = s.t("FE", FEE, 2, "Add access-review client",
    "Client and mutations with re-authentication for revoke and attest. Done when: Vitest covers both.", acs=[2, 4], deps=[be2], tag="fe")
ui = s.t("FE", UI, 6, "Build the access review screen for branch admins and the DPO",
    "`apps/web/app/(staff)/compliance/access-reviews/page.tsx`: list per scope with roles, last sign-in, MFA status as text, confirm or revoke per "
    "row, overdue state, attestation step. Done when: renders and passes axe.", acs=[1, 2, 3, 4], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review access reviews for privilege and revocation timing",
    "Check that reviewers see only their scope, cannot approve their own access, and that a revoke ends every session and SSE stream within 60 s. "
    "Verifies CTL-09, CTL-11 and CTL-14. Done when: findings fixed with tests.", acs=[1, 2], deps=[be2])
s.t("DOC", BE, 1, "Document access-review endpoints and the review cycle",
    "Endpoints, the quarterly cycle and the 14-day deadline in `docs/api/staff-api.md`. Done when: documented.", acs=[1, 3], deps=[be2])
s.qa(4, "Automate: AC1 lists per branch admin and operator grants for the DPO; AC2 revoke ends sessions within 60 s; AC3 alert after 14 days on a "
    "fake clock; AC4 attestation stored with the approved list. Playwright `apps/web/tests/e2e/access-review.spec.ts`. Done when: all four "
    "criteria pass in CI.", deps=[be2, ui])
