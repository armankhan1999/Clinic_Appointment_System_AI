"""E20 Cost estimates and the cashless-insurance companion (R2)."""

from common import A11Y, A11Y_NO_I18N, A11Y_PATIENT, PW_PATIENT, PW_WEB, QA_BASE, Epic

EPIC = Epic("E20")
EST = "apps/backend/src/clinic/estimates"

# ---------------------------------------------------------------- S01 tariff sync
s = EPIC.story("S01")
s.t("db", "DB", "DB", 4,
    "Create `tariffs`, `estimates` and `estimate_lines` with HIS tax tags and a share range",
    "Alembic revision in the 0025 group: `tariffs`, `estimates`, `estimate_lines` as in data LLD "
    "3.13, RLS T1 with FORCE, `uq_tariffs_version`, `ix_tariffs_lookup`, `ck_estimates_split`. "
    "Includes `tariffs.his_tax_tags_doc` (tax tags as the HIS sends them, E20-S01-AC1) and "
    "`estimates.patient_share_max_paise` (patient share shown as a range, E20-S02-AC1). No UPDATE path for prices except the sync job's upsert. Reversible. Done "
    "when: AC1 and AC4 storage rules hold in `apps/backend/tests/integration/estimates/test_tariff_schema.py` "
    "with the tenant B read returning nothing.",
    [1, 4], ["E20-S09:db", "P2-S04"])
s.t("int", "INT", "INT", 8,
    "Sync tariff lines, packages and room categories from the HIS daily at 02:00",
    "`tariffs.sync` job in `apps/backend/src/clinic/estimates/jobs.py` calling the connector `pull` "
    "for ChargeItemDefinition (FHIR) or the vendor adapter (backend LLD 10.8, BILLS capability) at "
    "02:00 tenant time: upsert lines, packages and room categories with `effective_from` and HIS tax "
    "tags; 60 s timeout, retried 3 times; a `sync_runs` row records lines added, changed and retired, "
    "HIS version and duration, shown on the connector health page (E04-S10); on failure the last good "
    "tariff stays and the integration admin is alerted. Done when: AC1, AC3 and AC5 pass in "
    "`apps/backend/tests/integration/estimates/test_tariff_sync.py` against the HIS fake.",
    [1, 3, 5], [":db", "E04-S03", "E04-S10", "E04-S12"])
s.t("be", "BE", "BE", 4,
    "Expose tariffs read-only with their as-of date and audit each sync",
    f"`{EST}/app/tariffs.py` and `GET /api/v1/tariffs` (backend LLD 7.3); no PUT, PATCH or DELETE "
    f"route exists, so writes return 405 (problem `METHOD_NOT_ALLOWED`); the estimate builder gets "
    f"Tariff as of = the last successful sync date. Each sync writes audit `tariff.sync` with the "
    f"system actor. Done when: AC2, AC3 and AC5 pass in "
    f"`apps/backend/tests/integration/estimates/test_tariffs_api.py`.",
    [2, 3, 5], [":int"])
s.t("doc", "DOC", "INT", 1,
    "Add the tariff sync failure runbook entry",
    "Runbook entry in `docs/operations/runbook.md`: tariff sync failed alert, what estimates show "
    "(Tariff as of), and how to re-run the sync. Done when: AC3 operating steps are documented.",
    [3], [":int"])
s.qa(6, "Automate E20-S01 acceptance tests for tariff sync",
     f"{QA_BASE}. Cases: 02:00 sync upserts lines with effective dates and tax tags and records "
     f"counts and duration, price edit attempts return 405, HIS timeout retried 3 times keeps the "
     f"last good tariff with Tariff as of and alerts, sync record and audit `tariff.sync`, tenant B "
     f"cannot read tenant A rows. Done when: AC1-AC5 are automated and green in CI.",
     [":be"])

# ---------------------------------------------------------------- S02 itemised estimate
s = EPIC.story("S02")
s.t("be", "BE", "BE", 8,
    "Build itemised estimates from synced tariffs and issue them as immutable dated PDFs",
    f"`{EST}/app/estimates.py` and `POST /api/v1/estimates`, `PATCH /api/v1/estimates/{{estimate_id}}` "
    f"(If-Match, draft only), `POST /api/v1/estimates/{{estimate_id}}/issue` (Idempotency-Key): lines "
    f"priced by code from synced tariffs with their HIS tax tags (no tax computed), the room line "
    f"flagged where the HIS marks it taxable, the payer's likely non-payables from "
    f"`payers.non_payables_doc`, patient share as a range (`patient_share_paise` to "
    f"`patient_share_max_paise`). Issue fixes the estimate number (`tenant_counters` EST), issue "
    f"date, tariff date, validity (tenant default 7 days) and the disclaimer, renders the PDF on the "
    f"`render` queue into `documents` (kind `estimate_pdf`), and refuses later edits with 409 "
    f"`CONFLICT`. Audit `estimate.issue` with actor and number; another tenant's estimate returns "
    f"404. Done when: AC1, AC2 and AC4 pass in `apps/backend/tests/integration/estimates/test_estimates.py`.",
    [1, 2, 4], ["E20-S01:be", "E20-S09:be", "P8-S05"])
s.t("int", "INT", "INT", 4,
    "Deliver the estimate link on WhatsApp with SMS fallback and a Not delivered state",
    "`notifications` kind `estimate` with a utility template per language linking to the patient "
    "viewer `/d/[token]` (link + OTP, P8-S05); `meta.send` retries 3 times, then an SMS link if the "
    "tenant enabled SMS; the delivery status reaches the desk as Not delivered so staff can hand over "
    "the PDF. Done when: AC3 and AC6 pass in `apps/backend/tests/integration/estimates/test_estimate_delivery.py`.",
    [3, 6], [":be", "E03-S06"])
s.t("fe", "FE", "FE", 3,
    "Add estimate builder hooks with draft ETags, idempotent issue and delivery status",
    "`apps/web/features/estimates/api.ts`: draft create and PATCH with If-Match, issue with "
    "Idempotency-Key and outcome-unknown handling, delivery status polling, PDF download. Done when: "
    "AC2 and AC6 data paths are covered by Vitest tests.",
    [2, 6], [":be", ":int"])
s.t("ui", "FE", "UI", 8,
    "Build the accessible estimate builder",
    f"`apps/web/app/(staff)/estimates/page.tsx` and `[id]/page.tsx`: package, room category and days, "
    f"payer, lines with tax tags and taxable flags, likely non-payables, share range, Tariff as of "
    f"banner (send disabled when the sync failed), Issue confirmation, delivery status and Download "
    f"PDF. Meets {A11Y_NO_I18N}. Done when: AC1, AC2, AC5 and AC6 pass in "
    f"`apps/web/tests/e2e/estimates.spec.ts` with axe-core.",
    [1, 2, 5, 6], [":fe"])
s.t("sec", "SEC", "SEC", 2,
    "Review estimates for health data, PDF access and immutability",
    "Review: procedure text encrypted (verifies CTL-39), patient link needs OTP and a 5-minute "
    "presigned URL (CTL-56), issued PDF immutable, 404 across tenants (CTL-15, CTL-16), no AI in any "
    "amount. Done when: the review note marks these verified for AC2-AC4.",
    [2, 3, 4], [":be"])
s.qa(6, "Automate E20-S02 acceptance tests for estimates",
     f"{QA_BASE}; {PW_WEB}. Cases: knee replacement package with a single room at INR 6,000 for 4 "
     f"days and Star Health payer (tax tags, taxable room flag, non-payables, share range), issue "
     f"freezes number, dates, validity and disclaimer, WhatsApp link with OTP in the patient's "
     f"language, Meta 5xx retried then SMS and Not delivered, tenant B 404 and audit "
     f"`estimate.issue`, keyboard and axe checks. Done when: AC1-AC6 are automated and green in CI.",
     [":ui", ":int"])

# ---------------------------------------------------------------- S03 policy card upload
s = EPIC.story("S03")
s.t("be", "BE", "BE", 8,
    "Accept policy card and e-card uploads through the scanned upload pipeline, never Aadhaar",
    f"`{EST}/app/insurance_documents.py`, patient routes `POST /api/patient/v1/uploads/current/presign` "
    f"and `POST /api/patient/v1/uploads/current/complete` (link + OTP, backend LLD 7.4) and WhatsApp "
    f"media intake: presigned PUT (5-minute URL) to the quarantine "
    f"prefix, JPG, PNG or PDF by magic bytes, at most 10 MB, GuardDuty malware scan; a clean object "
    f"moves to `<tenant_id>/insurance_card/<uuid>` in ap-south-1 with SSE-KMS and is linked through "
    f"`insurance_case_documents`; over-size, other types and infected files are rejected with a "
    f"message in the caregiver's language; the file is not kept (an infected object is deleted from "
    f"quarantine) and only a `documents` record marked `infected`, never served, stays as evidence. "
    f"The requested-documents list never "
    f"includes Aadhaar; any recognised 12-digit Aadhaar pattern is never stored as a field and the "
    f"desk is prompted to ask for a masked copy. The case must belong to the caller's verified "
    f"account in the tenant, else 404; checklist of received and missing documents from the payer "
    f"checklist. Audit `insurance.doc_upload`. Done when: AC1-AC5 API paths pass in "
    f"`apps/backend/tests/integration/estimates/test_insurance_uploads.py`.",
    [1, 2, 3, 4, 5], ["E20-S06:db", "E08-S05-T02", "E08-S05", "P8-S03", "P8-S05-T01", "E08-S11"])
s.t("fe", "FE", "FE", 4,
    "Add the patient upload client with presigned PUT, progress and scan status",
    "`apps/patient/features/uploads/`: call `/uploads/current/presign`, PUT to the presigned URL with "
    "progress, call `/uploads/current/complete`, poll scan status, checklist query; client-side size and type check mirrors the server. Done when: "
    "AC1, AC2 and AC4 data paths are covered by Vitest tests.",
    [1, 2, 4], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the patient insurance document upload page",
    f"`apps/patient/app/[lang]/upload/[token]/page.tsx`: file picker, per-file status (Scanning, "
    f"Received, Rejected with reason), checklist of received and missing documents, no Aadhaar "
    f"request. Meets {A11Y_PATIENT}. Done when: AC2-AC5 pass in `apps/patient/tests/e2e/insurance-upload.spec.ts` with "
    f"axe-core.",
    [2, 3, 4, 5], [":fe"])
s.t("sec", "SEC", "SEC", 3,
    "Security review of insurance uploads, malware scanning and the Aadhaar guard",
    "Review: content-type by magic bytes, size limit, quarantine and scan before release, an "
    "infected upload leaves only a never-served `infected` record (verifies CTL-55), Aadhaar never stored (CTL-45), tenant-prefixed keys (CTL-18), OTP-gated case access "
    "(CTL-56), object checks (CTL-15). EICAR and Aadhaar samples are part of the review. Done when: "
    "the review note marks these verified for AC1-AC3 and AC5 with no open high finding.",
    [1, 2, 3, 5], [":be"])
s.t("doc", "DOC", "BE", 1,
    "Document the patient upload endpoint",
    "Add `POST /api/patient/v1/uploads/current/presign` and `/uploads/current/complete` with types, "
    "size limit and rejection reasons to "
    "`docs/api/patient-api.md`. Done when: AC1 and AC2 contracts are documented.",
    [1, 2], [":be"])
s.qa(6, "Automate E20-S03 acceptance tests for policy card uploads",
     f"{QA_BASE}; {PW_PATIENT}. Cases: JPG, PNG and PDF up to 10 MB stored under the tenant prefix "
     f"with SSE-KMS, 10 MB + 1 byte and wrong type rejected with nothing kept, EICAR rejected with the "
     f"object deleted and only an `infected` document record that is never served, Aadhaar "
     f"pattern not stored and desk prompted, checklist received and missing, case of another account "
     f"404, audit `insurance.doc_upload`, keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC5 are "
     f"automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S04 AI extraction
s = EPIC.story("S04")
s.t("ai", "AI", "AI", 12,
    "Add the `policy_card_extract` AI task with source crops, confidence and a completeness check",
    "Prompt `apps/backend/src/clinic/assistant/prompts/policy_card_extract/v1.md` and the "
    "`policy_card_extract` task in `assistant/app/ai_tasks.py` on `ai-batch` (Vertex AI asia-south1, "
    "15 s, backend LLD 9.3): proposes insurer, TPA, policy number, member ID, validity dates, sum "
    "insured and holder name, each with its source crop and confidence, labelled AI suggestion; the "
    "Aadhaar guard runs on recognised text; traces are Presidio-redacted. The completeness check "
    "against the insurer checklist is code, not model output. Timeout returns "
    "`extraction_unavailable`. Policy-card cases added to the AI tasks evaluation suite with tenant "
    "thresholds (synthetic cards only). Done when: AC1, AC3, AC4 and AC5 (redacted traces) pass in "
    "`apps/backend/tests/integration/assistant/test_policy_card_extract.py` and the eval gate in CI.",
    [1, 3, 4, 5], ["E20-S03:be", "P6-S02", "P6-S03", "P6-S06"])
s.t("be", "BE", "BE", 8,
    "Keep extracted fields as suggestions until the TPA desk confirms each one",
    f"`POST /api/v1/insurance-cases/{{case_id}}/document-checks` (202, backend LLD 7.3) stores "
    f"suggestions per field in `insurance_case_documents.extracted_ct` (value, crop reference, "
    f"confidence, state). `POST /api/v1/insurance-cases/{{case_id}}/fields/{{field}}/confirm` "
    f"accepts or corrects one field and only then writes it to the case "
    f"(`insurance_cases.policy_number_ct`, `member_id_ct`); Ready to submit is refused with 409 "
    f"`CONFLICT` while any field is unconfirmed; nothing from the AI output is sent to the patient or "
    f"insurer. Each confirmation writes audit `insurance.field_confirm` (actor, field, accepted or "
    f"corrected) and a Langfuse score; `GET /api/v1/insurance/extraction-accuracy?month=` reports "
    f"accepted versus corrected. Another tenant's case returns 404. Done when: AC2, AC3, AC5 and AC6 "
    f"pass in `apps/backend/tests/integration/estimates/test_field_confirmation.py`.",
    [2, 3, 5, 6], [":ai", "E20-S06:db"])
s.t("fe", "FE", "FE", 2,
    "Add document-check and field confirmation hooks",
    "`apps/web/features/insurance/api.ts`: start check (202 then poll), per-field confirm and correct "
    "mutations, Ready to submit state. Done when: AC2 data paths are covered by Vitest tests.",
    [2], [":be"])
s.t("ui", "FE", "UI", 8,
    "Build the field-by-field review screen for AI-extracted policy card fields",
    f"Review panel in `apps/web/app/(staff)/insurance/[caseId]/page.tsx`: each field beside its source "
    f"crop with confidence and an AI suggestion label, Confirm and Edit per field, Ready to submit "
    f"disabled with the reason, Extraction unavailable with an empty manual form. Meets {A11Y}. Done "
    f"when: AC1, AC2, AC4 and AC6 pass in `apps/web/tests/e2e/insurance-review.spec.ts` with axe-core.",
    [1, 2, 4, 6], [":fe"])
s.t("sec", "SEC", "SEC", 3,
    "Review AI extraction for residency, redaction and human confirmation",
    "Review: Vertex AI asia-south1 with caching off (verifies CTL-53), Presidio before traces "
    "(CTL-46), Aadhaar never extracted (CTL-45), every field confirmed by a named person (CTL-49). "
    "Done when: the review note marks these verified for AC1, AC2 and AC5 with no open high finding.",
    [1, 2, 5], [":be"])
s.qa(6, "Automate E20-S04 acceptance tests for policy card extraction",
     f"{QA_BASE}; {PW_WEB}. Cases: proposed fields with crops and confidence, nothing saved before "
     f"Confirm, Ready to submit blocked, missing documents listed and nothing sent out, 15 s timeout "
     f"shows the manual form, accepted and corrected logged for the accuracy report, audit "
     f"`insurance.field_confirm`, tenant B 404, keyboard, contrast and axe checks in English and Hindi, eval suite run. "
     f"Done when: AC1-AC6 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S05 status updates
s = EPIC.story("S05")
s.t("be", "BE", "BE", 6,
    "Record pre-authorisation steps from the HIS or the desk and send one update per step",
    f"`{EST}/app/insurance_cases.py`: steps submitted, query raised, approved (amount), "
    f"enhancement, final authorisation requested, final approved and rejected, from an HIS event "
    f"(inbox-integration) or `POST /api/v1/insurance-cases/{{case_id}}/events`; one notification per "
    f"step in the patient's language; the amount only when the desk or HIS supplied it; a query lists "
    f"exactly the items the desk entered (no AI). Audit `insurance.status` with its source (HIS or "
    f"desk); another tenant's case returns 404. Done when: AC1, AC2 and AC4 pass in "
    f"`apps/backend/tests/integration/estimates/test_preauth_updates.py`.",
    [1, 2, 4], ["E20-S06:db", "E04-S03"])
s.t("int", "INT", "INT", 4,
    "Register insurance step templates and send them with SMS fallback",
    "Utility templates per step and language (E03-S04) for `notifications` kind `insurance_update`; "
    "`meta.send` retries 3 times, then SMS if enabled; the desk sees Not delivered. Done when: AC1 "
    "and AC3 pass in `apps/backend/tests/integration/estimates/test_insurance_messages.py` against "
    "the fake Meta adapter.",
    [1, 3], [":be", "E03-S04", "E03-S06"])
s.t("sec", "SEC", "SEC", 2,
    "Review insurance status messages for content and isolation",
    "Review: message content carries no clinical text beyond the step (verifies CTL-37), source "
    "recorded in audit (CTL-57), 404 across tenants (CTL-15). Done when: the review note marks these "
    "verified for AC1, AC2 and AC4.",
    [1, 2, 4], [":be"])
s.qa(4, "Automate E20-S05 acceptance tests for pre-authorisation updates",
     f"{QA_BASE}. Cases: one template per step in the patient's language with the amount only when "
     f"supplied, query lists exactly the desk's items, Meta 5xx retried then SMS and Not delivered, "
     f"tenant B 404, audit `insurance.status` with source. Done when: AC1-AC4 are automated and "
     f"green in CI.",
     [":int"])

# ---------------------------------------------------------------- S06 IRDAI clocks
s = EPIC.story("S06")
s.t("db", "DB", "DB", 4,
    "Create `insurance_cases`, `insurance_case_documents` and append-only `insurance_case_events`",
    "Alembic revision in the 0025 group as in data LLD 3.13: RLS T1 with FORCE, "
    "`insurance_case_events` append-only (T5) with `recorded_at` defaulting to the server clock and "
    "`ck_insurance_case_events_correction` (a correction names the event it corrects and needs a "
    "reason). Reversible. Done when: AC1 and AC4 storage rules hold in "
    "`apps/backend/tests/integration/estimates/test_insurance_schema.py` (UPDATE and DELETE refused "
    "42501, correction without reason refused, tenant B insert refused).",
    [1, 4], ["E20-S09:db", "P2-S04"])
s.t("be", "BE", "BE", 6,
    "Record IRDAI clock events from the server clock and run the 1-hour and 3-hour timers",
    f"`{EST}/app/clock.py`: Final authorisation requested from the desk or the HIS stores "
    f"`discharge_auth_requested_at` from `shared.clock` (NTP-synced, UTC), never from the client, and "
    f"it never changes; a correction is a new event with a mandatory reason (422 otherwise). "
    f"`scheduled_jobs` timers `irdai_preauth_1h` and `irdai_discharge_3h` (backend LLD 8.5): 1 hour "
    f"without a pre-authorisation decision shows Over 1 hour (para 15(b)) and alerts the desk; 3 hours "
    f"without Final approved alerts the desk and finance manager with the para 16(b) note; timers are "
    f"cancelled on the decision. Done when: AC1-AC3 pass in "
    f"`apps/backend/tests/integration/estimates/test_irdai_clocks.py` with a frozen clock.",
    [1, 2, 3], [":db", "P4-S08"])
s.t("pdf", "BE", "BE", 4,
    "Export the case timeline as a PDF with UTC and local times",
    f"`GET /api/v1/insurance-cases/{{case_id}}/timeline.pdf`: every step with UTC and tenant local "
    f"time, actor and source (HIS or desk), from the latest uncorrected event of each kind plus the "
    f"corrections; each step already has its audit entry. Done when: AC4 passes in "
    f"`apps/backend/tests/integration/estimates/test_timeline_export.py`.",
    [4], [":be"])
s.t("fe", "FE", "FE", 2,
    "Add case timeline hooks with live timers",
    "`apps/web/features/insurance/timeline-api.ts`: timeline query, record-event and correction "
    "mutations, timers computed from server timestamps and refreshed every minute. Done when: AC1 and "
    "AC5 data paths are covered by Vitest tests.",
    [1, 5], [":pdf"])
s.t("ui", "FE", "UI", 6,
    "Build the case timeline with text timers and corrections",
    f"Timeline panel in `apps/web/app/(staff)/insurance/[caseId]/page.tsx`: running timers in text, "
    f"not colour alone, Over 1 hour shown as text, correction dialog with mandatory reason, timeline "
    f"export. Meets {A11Y}. Done when: AC1, AC2, AC3 and AC5 pass in "
    f"`apps/web/tests/e2e/insurance-timeline.spec.ts` with axe-core.",
    [1, 2, 3, 5], [":fe"])
s.t("comp", "DOC", "COMP", 2,
    "Check the IRDAI alert wording against the Master Circular paragraphs",
    "Review the alert texts and on-screen notes against IRDAI Master Circular on Health Insurance "
    "Business (29 May 2024) paras 15(b), 16(a) and 16(b) and record them in "
    "`docs/compliance/irdai-cashless-clocks.md`. Done when: AC2 and AC3 wording is approved there.",
    [2, 3], [])
s.t("sec", "SEC", "SEC", 2,
    "Review clock evidence integrity and case access",
    "Review: server-clock timestamps and append-only events (verifies CTL-57), health data in case "
    "fields encrypted (CTL-39), 404 across tenants (CTL-15). Done when: the review note marks these "
    "verified for AC1, AC4 and AC5.",
    [1, 4, 5], [":be"])
s.qa(6, "Automate E20-S06 acceptance tests for IRDAI clock timestamps",
     f"{QA_BASE}; {PW_WEB}. Cases: server UTC timestamp immutable with corrections as new entries "
     f"with reason, 3-hour alert with the 16(b) note, Over 1 hour after a pre-authorisation request, "
     f"timeline PDF with UTC and local time and every step audited, timers as text, tenant B 404, "
     f"keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC5 are automated and green in CI.",
     [":ui", ":pdf"])

# ---------------------------------------------------------------- S07 emergency never blocked
s = EPIC.story("S07")
s.t("be", "BE", "BE", 6,
    "Skip every money and document step for emergency registrations",
    "Emergency path in `apps/backend/src/clinic/scheduling/app/registration.py`: an encounter "
    "flagged emergency requires no estimate, deposit, payment link or document, and the path calls "
    "none of the payments or estimates services; configurations that would make payment or "
    "documents mandatory for an emergency department are refused with 422 `EMERGENCY_NOT_GATED` in "
    "the payment rules and payer checklist validators. Setting the flag writes audit "
    "`encounter.emergency_flag` with the actor. The change ships with "
    "`test_emergency_admission_without_money_or_document_services`, which replaces every payments, "
    "estimates and document service with a fake that raises and is part of the default CI suite. "
    "Done when: AC1-AC4 pass in "
    "`apps/backend/tests/integration/scheduling/test_emergency_registration.py`.",
    [1, 2, 3, 4], ["E19-S09:be", "E20-S09:be", "E01-S03"])
s.t("fe", "FE", "FE", 2,
    "Add emergency registration hooks",
    "`apps/web/features/registration/api.ts`: registration mutation with the emergency flag; the "
    "client never waits on payment or document queries when the flag is set. Done when: AC1 data "
    "path is covered by Vitest tests.",
    [1], [":be"])
s.t("ui", "FE", "UI", 4,
    "Add the emergency flag to the registration screen",
    f"`apps/web/app/(staff)/registration/page.tsx`: an Emergency control that removes estimate, "
    f"deposit, payment and document steps from the flow. Meets {A11Y}. Done when: AC1 and AC4 pass "
    f"in `apps/web/tests/e2e/emergency-registration.spec.ts` with axe-core.",
    [1, 4], [":fe"])
s.qa(4, "Automate E20-S07 acceptance tests including the no-dependency emergency regression",
     f"{QA_BASE}; {PW_WEB}. Cases: emergency admission completes with every payment, estimate and "
     f"document service replaced by fakes that fail, 422 `EMERGENCY_NOT_GATED` on gating "
     f"configurations, audit `encounter.emergency_flag`, keyboard, contrast and axe checks in English and Hindi. The "
     f"regression test runs in the default CI suite. Done when: AC1-AC4 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S08 patient share at discharge
s = EPIC.story("S08")
s.t("be", "BE", "BE", 6,
    "Request the patient share at discharge from the HIS final bill, never a typed amount",
    f"`POST /api/v1/insurance-cases/{{case_id}}/share-request` in `{EST}/app/discharge.py`: reads "
    f"the patient share from the HIS final bill; creates an E19 intent of purpose `discharge_share` "
    f"idempotently (Idempotency-Key) and sends the link to the patient or caregiver; on "
    f"`payment.captured` the case shows Patient share paid and the E19-S06 HIS posting runs. If the "
    f"bill amount is unavailable no link is created and the desk sees Bill amount unavailable; the "
    f"API accepts no amount from the client. Audit `insurance.share_request` per request; another "
    f"tenant's case returns 404. Done when: AC1, AC2 and AC4 pass in "
    f"`apps/backend/tests/integration/estimates/test_discharge_share.py`.",
    [1, 2, 4], ["E19-S02:be", "E19-S06:int", "E20-S06:db"])
s.t("int", "INT", "INT", 4,
    "Read the HIS final bill and map gateway UPI-limit refusals",
    "Connector read of the final bill (Invoice) added to the `HisConnector` adapters of E04-S03-T03 "
    "(BILLS capability, backend LLD 10.8) with a 15 s timeout; the gateway's refusal of an amount "
    "above the merchant's UPI per-transaction limit, whatever code the gateway uses, is returned as "
    "422 `PAYMENT_REJECTED` with a reason shown to the desk, and the payment page offers the "
    "gateway's other methods. Done when: AC1, AC3 and AC4 pass in "
    "`apps/backend/tests/integration/estimates/test_final_bill_read.py` using the gateway's test "
    "mode or a stub that returns the refusal.",
    [1, 3, 4], [":be", "E04-S03-T03", "E19-S02:int"])
s.t("sec", "SEC", "SEC", 2,
    "Review discharge payments for amount integrity",
    "Review: amount only from the HIS bill in paise (verifies CTL-35), idempotent intent (CTL-24), "
    "404 across tenants (CTL-15). Done when: the review note marks these verified for AC1, AC2 and "
    "AC4.",
    [1, 2, 4], [":be"])
s.qa(4, "Automate E20-S08 acceptance tests for the discharge share",
     f"{QA_BASE}; gateway and HIS replaced by fakes at the adapter boundary. Cases: 1245000 paise "
     f"link created once, capture marks Patient share paid and posts to the HIS, a UPI limit refusal "
     f"from the gateway's test mode or a stub returned as 422 `PAYMENT_REJECTED` and shown with other "
     f"methods, HIS 15 s timeout creates no link and allows no typed amount, audit "
     f"`insurance.share_request`, tenant B 404. Done when: AC1-AC4 are automated and green in CI.",
     [":int"])

# ---------------------------------------------------------------- S09 insurance settings
s = EPIC.story("S09")
s.t("db", "DB", "DB", 2,
    "Create the `payers` table",
    "Alembic revision opening the 0025 estimates group: `payers` as in data LLD 3.13 "
    "(`non_payables_doc`, `checklist_doc`, `desk_contact`), RLS T1 with FORCE, unique code per tenant. "
    "Reversible. Done when: AC1 storage holds in `apps/backend/tests/integration/estimates/test_payers_schema.py` "
    "with the tenant B insert refused.",
    [1], ["P2-S04"])
s.t("be", "BE", "BE", 6,
    "Serve payer, non-payable, checklist and estimate validity settings",
    f"`{EST}/app/insurance_settings.py` with `GET`/`POST /api/v1/payers` and "
    f"`PATCH /api/v1/payers/{{payer_id}}` (FIN; If-Match) and estimate validity as "
    f"`clinic_settings.settings_doc` key `estimates.validity_days` (1-90); 0 or over 90 returns 422 "
    f"`VALIDATION_ERROR` naming the field. Estimates and cases copy the checklist and non-payable "
    f"version at creation, so changes apply only afterwards. Audit `insurance.settings_update` with "
    f"before and after; another tenant's payer returns 404. Done when: AC1-AC3 API paths pass in "
    f"`apps/backend/tests/integration/estimates/test_insurance_settings.py`.",
    [1, 2, 3], [":db", "P2-S06"])
s.t("fe", "FE", "FE", 2,
    "Add insurance settings hooks",
    "`apps/web/features/insurance-settings/api.ts`: payers list and edit with If-Match, validity "
    "setting, field-error mapping. Done when: AC2 mapping is covered by Vitest tests.",
    [2], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the insurance settings page",
    f"`apps/web/app/(staff)/settings/insurance/page.tsx`: payer list, non-payable items, document "
    f"checklist, TPA desk contact, estimate validity. Meets {A11Y}. Done when: AC1-AC3 pass in "
    f"`apps/web/tests/e2e/insurance-settings.spec.ts` with axe-core.",
    [1, 2, 3], [":fe"])
s.t("doc", "DOC", "BE", 1,
    "Document the insurance tenant settings",
    "Add payers, non-payables, checklists, desk contacts and `estimates.validity_days` (1-90, "
    "default 7) to `docs/operations/tenant-settings.md` and the endpoints to `docs/api/staff-api.md`. "
    "Done when: AC1 and AC2 rules are documented.",
    [1, 2], [":be"])
s.qa(4, "Automate E20-S09 acceptance tests for insurance settings",
     f"{QA_BASE}; {PW_WEB}. Cases: payer with 5 non-payables and 6 checklist documents applies to "
     f"new estimates and cases only, validity 0 and 91 return 422 naming the field, audit "
     f"`insurance.settings_update`, tenant B payer 404, keyboard, contrast and axe checks in English and Hindi. Done when: "
     f"AC1-AC3 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S10 AI document-read cost
s = EPIC.story("S10")
s.t("db", "DB", "DB", 2,
    "Prove the AI cost ledger refuses changes for document reads",
    "No new meter: document reads are counted on `meter.ai_token` with `attributes.purpose = "
    "'document_read'` (data LLD meter catalogue; the criterion's ai.document_read cost event), billed "
    "only when the plan says so. This task adds the integration test that `clinic_app` cannot UPDATE "
    "or DELETE `usage_events` or `ai_usage` (T5) and checks that the purpose value is in the "
    "`ai_usage.purpose` list. Done when: AC1 and AC4 prerequisites pass in "
    "`apps/backend/tests/integration/platform/test_document_read_meter.py`.",
    [1, 4], ["E05-S07", "P6-S07"])
s.t("ai", "AI", "AI", 3,
    "Record every policy-card extraction call once in `ai_usage`",
    "`apps/backend/src/clinic/assistant/app/metering.py`: one `ai_usage` row per provider call with "
    "its own request ID (a retry after a timeout is a separate row), purpose `document_read`, model, "
    "input and output tokens, branch and cost in paise from the versioned price table (backend LLD "
    "9.10). Done when: AC1 and AC2 pass in `apps/backend/tests/integration/assistant/test_document_read_usage.py`.",
    [1, 2], [":db", "E20-S04:ai", "P6-S07-T02"])
s.t("be", "BE", "BE", 3,
    "Copy document-read usage to the ledger and show it in the operations cost view",
    "Metering consumer writes `usage_events` with feature `meter.ai_token`, `attributes.purpose = "
    "'document_read'`, model, tokens and cost in paise, and the `ai_usage` ID as idempotency key, "
    "billed only when the plan says so; the operations cost view (`GET /api/ops/v1/ai/costs`, backend "
    "LLD 7.5) lists AI document-read cost per tenant read from `usage_events` directly (not the hourly "
    "`usage_rollups`), so it appears within 15 minutes; tenant users see only their own events. Done "
    "when: AC1, AC3 and AC4 pass in `apps/backend/tests/integration/platform/test_document_read_ledger.py`.",
    [1, 3, 4], [":ai", "E05-S07-T02"])
s.t("sec", "SEC", "SEC", 2,
    "Review document-read metering for idempotency and ledger integrity",
    "Review: one row per provider call and idempotent copy (verifies CTL-24), append-only ledger and "
    "tenant-scoped reads (CTL-16), cost budgets (CTL-50). Done when: the review note marks these "
    "verified for AC2 and AC4.",
    [2, 4], [":be"])
s.qa(3, "Automate E20-S10 acceptance tests for AI document-read cost",
     f"{QA_BASE}. Cases: one `meter.ai_token` event with purpose `document_read`, tenant, facility, "
     f"model, tokens and paise per call, a retried call recorded twice with separate request IDs, the "
     f"ops cost view within 15 minutes read from the ledger, UPDATE and "
     f"DELETE refused, tenant B sees nothing of tenant A. Done when: AC1-AC4 are automated and green "
     f"in CI.",
     [":be"])
