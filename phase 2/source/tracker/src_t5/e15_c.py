"""E15 E-prescription and reports on WhatsApp: stories S09-S12 (release R2).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, RLS, STAFF_LANG, WEB_E2E, Story


def s09() -> Story:
    s = Story("E15-S09")
    s.t("comp", "SEC", "comp", 2,
        "Confirm the AI terms and TPG position that decide whether dictation may be switched on",
        "Check Vertex AI service-specific terms for clinical documentation (the Gemini API additional terms bar use "
        "in clinical practice; the story marks this Not verified and the decision sits with the user and counsel) "
        "and record the Telemedicine Practice Guidelines 5.4 position that AI assists and the registered doctor "
        "prescribes. Until the terms are confirmed the dictation switch of E15-S09-AC1 stays off for every tenant. "
        "Done when: a written finding with sources exists for E15-S09-AC1 and AC4 and is handed to the user.",
        [1, 4])
    s.t("ai", "AI", "ai", 12,
        "Draft prescription lines from dictation with redaction, a drug-presence guard and a timeout",
        "The `rx_dictation` task (LLD 9.3) on the `ai-batch` queue runs only where SlotSense operations switched AI "
        "dictation on (feature override `F15.dictation` through P2-S07-T05, off by default): speech-to-text "
        "transcript (provider per ADR-217, Not verified), Presidio redaction of patient identifiers first "
        "(P6-S03-T01), Gemini flash with structured output through the routing table (P6-S02-T01), and a guard that "
        "drops any drug name not present in the transcript; schedule wording comes from approved phrases. An 8 s "
        "budget returns Dictation unavailable, type instead and saves nothing. Tokens are metered per tenant "
        "(P6-S07-T02) and the tenant kill switch stops dictation within 1 minute (P6-S08-T03). Prompt versioned in "
        "the registry (P6-S05-T02). "
        "Done when: E15-S09-AC1, AC3 and AC5 pass in `" + BE_TESTS + "/integration/assistant/test_rx_dictation.py` "
        "with a fake model, including the switched-off case.",
        [1, 3, 5], ["comp", "P2-S07-T05", "P6-S02-T01", "P6-S03-T01", "P6-S05-T02", "P6-S07-T02", "P6-S08-T03"])
    s.t("ai-eval", "AI", "ai", 12,
        "Build the 200-item synthetic dictation set and gate changes and the switch on it",
        "Doctors and staff write at least 200 English, Hindi and regional dictations for the purpose from synthetic "
        "cases (no patient data) with expected lines, held as the `rx_dictation` suite in `eval_cases` and approved "
        "item by item by the Quality and NABH coordinator who owns the set. Add the suite to the CI eval gate "
        "(P6-S06-T01, P6-S06-T02): a prompt or model change is blocked unless zero drugs the doctor never said "
        "appear and field accuracy meets the tenant's release threshold. While the suite holds fewer than 200 "
        "approved items, the `F15.dictation` override cannot be switched on for any tenant. "
        "Done when: E15-S09-AC2 is enforced by a failing CI run on a seeded bad prompt and by a refused switch-on "
        "with 199 approved items.",
        [2], ["ai", "P6-S06-T01", "P6-S06-T02"])
    s.t("be", "BE", "be", 6,
        "Accept dictations, store AI lines as unticked drafts and purge unsigned drafts after 24 hours",
        "`POST /api/v1/prescriptions/{prescription_id}/dictations` (LLD, 202) is refused with the P2-S07 "
        "switched-off code while `F15.dictation` is off, and otherwise stores the result as lines with source "
        "`ai_draft`, unticked, which the sign rule of E15-S02 blocks until each is ticked, edited or deleted. "
        "Unsigned AI drafts stay in the doctor's tenant and a `scheduled_jobs` timer deletes them after 24 hours; "
        "patient-facing renderers never read drafts. Audit `rx.ai_draft` records model version, prompt version and "
        "each line's action (accepted, edited, deleted) without clinical text. "
        "Done when: E15-S09-AC1, AC4 and AC6 pass in `" + BE_TESTS + "/integration/care/test_rx_ai_draft.py`.",
        [1, 4, 6], ["ai", "E15-S02:be"])
    s.t("fe", "FE", "fe", 4,
        "Record dictation in the browser and poll for the draft",
        "In `apps/web/features/prescriptions/use-dictation.ts`: offer dictation only when `/auth/me` reports "
        "`F15.dictation` on; microphone capture (Permissions-Policy allows it only on `/prescriptions/[id]`, frontend "
        "LLD 12.3), upload with `Idempotency-Key`, wait for the 202 result, and show Dictation unavailable on timeout "
        "with typing still possible. "
        "Done when: Vitest covers the hidden control of E15-S09-AC1 and the timeout path of AC3.",
        [1, 3], ["be"])
    s.t("ui", "FE", "ui", 4,
        "Style and announce AI draft lines distinctly on the pad",
        "AI draft lines carry a visible AI draft label and an accessible description announced by screen readers, "
        "with tick, edit and delete per line, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: E15-S09-AC1 and the CI part of AC7 pass their Playwright and axe checks.",
        [1, 7], ["fe"])
    s.t("sec", "SEC", "sec", 3,
        "Review dictation against the AI controls",
        "Verifies CTL-46 (redaction before model and trace), CTL-47 (drug-presence guard), CTL-49 (doctor approves "
        "every line), CTL-50 (kill switch, budgets and the off-by-default switch), CTL-51 (eval gate and the "
        "200-item rule), CTL-53 (Mumbai endpoint) and CTL-54 (masked traces). "
        "Done when: E15-S09-AC1, AC2, AC4, AC5 and AC6 are confirmed.",
        [1, 2, 4, 5, 6], ["be", "ai-eval"])
    s.t("doc", "DOC", "ai", 1,
        "Document the dictation endpoint, the switch and the kill-switch effect",
        "Update `docs/api/staff-api.md` and add to `docs/operations/runbook.md` the dictation switch rules (terms "
        "confirmed and 200 approved eval items), the outage behaviour and the kill switch. "
        "Done when: the docs cover E15-S09-AC1, AC3 and AC5.",
        [1, 3, 5], ["be"])
    s.qa(8, "Automate every E15-S09 criterion",
         "`" + BE_TESTS + "/integration/care/test_rx_ai_draft.py` and `test_rx_dictation.py` with a fake model (AC1 "
         "labelled unticked lines and no dictation while switched off, AC3 8 s timeout saves nothing, AC4 drafts "
         "never in patient output, AC5 redaction, metering and kill switch within 1 minute, AC6 audit and 24-hour "
         "purge), the CI eval gate run and the 199-item refusal (AC2), and `" + WEB_E2E + "/rx-dictation.spec.ts` "
         "with a " + A11Y + " (AC7). "
         "Done when: all seven criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s10() -> Story:
    s = Story("E15-S10")
    s.t("be", "BE", "be", 6,
        "Track ABHA link status and tell the patient only after a confirmed link",
        "In `care/app/abha_links.py`: when the tenant's HIS is the HIP and confirms a care-context link, store only "
        "`abha_linked_at` on the prescription or report and add the line saying the record is also in the ABHA app "
        "to the patient's next message; for a patient without a verified ABHA (E08-S02-T02), link nothing and send "
        "the ABHA prompt at most once per visit; after 24 hours of gateway failures mark the link failed for the "
        "integration admin and never claim the record is in ABHA. "
        "Done when: E15-S10-AC1, AC3 and AC4 pass in `" + BE_TESTS + "/integration/care/test_abha_links.py`.",
        [1, 3, 4], ["E15-S03:int", "E15-S06:be", "E08-S02-T02"])
    s.t("int", "INT", "int", 16,
        "Link care contexts and serve encrypted PrescriptionRecord bundles as HIP where the HIS cannot",
        "For tenants whose HIS cannot link and that passed ABDM M2 through E08: on the ABDM V3 client of "
        "E08-S02-T01, link the teleconsult prescription's care context through the gateway with the tenant "
        "facility's `X-HIP-ID`, and serve the NRCeS PrescriptionRecord bundle encrypted with Fidelius only against a "
        "valid consent artefact; retries with backoff for 24 hours; audit `abdm.link` and `abdm.push` with "
        "care-context reference, consent artefact ID and tenant; only tenant A's records under tenant A's facility "
        "ID. M2 certification itself is outside this task. "
        "Done when: E15-S10-AC2, AC4 and AC5 pass against the ABDM sandbox fake in `test_abha_links.py`.",
        [2, 4, 5], ["be", "E08-S02-T01"])
    s.t("sec", "SEC", "sec", 3,
        "Review ABDM linking and data push",
        "Verifies CTL-34 (gateway auth, `X-HIP-ID` per facility, Fidelius), CTL-44 (consent artefact checked before "
        "every push), CTL-16 (tenant A records only) and CTL-57 (link and push audit). "
        "Done when: E15-S10-AC2 and AC5 are confirmed.",
        [2, 5], ["int"])
    s.qa(8, "Automate every E15-S10 criterion",
         "`" + BE_TESTS + "/integration/care/test_abha_links.py` with a fake ABDM gateway and HIS: AC1 status-only "
         "storage and the next message, AC2 consent-gated encrypted bundle, AC3 no ABHA and one prompt per visit, "
         "AC4 24-hour retries then failed with no claim, AC5 audit and tenant facility binding. "
         "Done when: all five criteria pass in CI.",
         ["sec"])
    return s


def s11() -> Story:
    s = Story("E15-S11")
    s.t("db", "DB", "db", 3,
        "Create `partner_pharmacies` and `result_hold_rules` in revision 0024",
        "Add both tables as data LLD 3.10 specifies with " + RLS + ", with `partner_pharmacies.source` "
        "(tenant_partner or patient_entered) so pharmacies typed by a patient in E15-S05 never appear in the partner "
        "list, and `partner_pharmacies.whatsapp_opt_in_at` (not in the data LLD) recording when a partner opted in "
        "to messages from the hospital's WhatsApp number (E15-S05-AC3). "
        "Done when: E15-S11-AC1 and AC3 have their storage and `test_migrations.py` passes.",
        [1, 3], ["P2-S04-T05"])
    s.t("be", "BE", "be", 8,
        "Save document settings, letterhead, hold list, pharmacies and the on-call doctor with plan gating",
        "Serve signature tier, delivery mode and the branch's on-call doctor for critical results "
        "(`alerts.on_call_doctor_staff_user_id`, a staff user with a doctor link; E15-S07, E17-S07) through "
        "`PATCH /api/v1/branches/{branch_id}/settings` (LLD); the letterhead through "
        "`POST /api/v1/branches/{branch_id}/letterhead-uploads` (LLD; presigned upload, PNG or SVG under 1 MB, "
        "otherwise 413 for the size and 415 for the type, malware scan, SVG sanitised and only ever rasterised into PDFs); the hold list through "
        "`GET` and `POST /api/v1/result-hold-rules` and `DELETE /api/v1/result-hold-rules/{rule_id}`; partner "
        "pharmacies, with their WhatsApp opt-in date, through `/api/v1/partner-pharmacies` (LLD api-care). Changes "
        "apply to documents rendered after saving; without F15 the API returns 403 `FEATURE_NOT_IN_PLAN`; audit "
        "`documents.settings_update` with before and after; a tenant B branch returns 404. "
        "Done when: E15-S11-AC1 to AC3 pass in `" + BE_TESTS + "/integration/care/test_document_settings.py`.",
        [1, 2, 3], ["db", "P2-S06-T03", "P2-S07-T02"])
    s.t("fe", "FE", "fe", 2,
        "Add document settings calls and the letterhead upload to the data layer",
        "Hooks in `apps/web/features/settings/use-document-settings.ts`: If-Match writes, presigned upload with "
        "size and type checked before upload, scan status polling. "
        "Done when: Vitest covers the 422 path of E15-S11-AC1.",
        [1], ["be"])
    s.t("ui", "FE", "ui", 6,
        "Build the Documents section of the branch settings page",
        "Documents section in `/settings/branches/[branchId]`: letterhead upload, signature tier, delivery mode, "
        "hold list editor, partner pharmacies with opt-in date, and the on-call doctor picker, hidden on the Clinic "
        "plan, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: the CI part of the page check in E15-S11-AC3 passes and AC2 hides the section.",
        [1, 2, 3], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review document settings uploads and scope",
        "Verifies CTL-55 (upload pipeline and scan), CTL-22 (SVG never served as active content), CTL-03 (F15 "
        "gate), CTL-15 (tenant B branch 404) and CTL-57. "
        "Done when: E15-S11-AC1 to AC3 are confirmed.",
        [1, 2, 3], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the document settings endpoints",
        "Update `docs/api/staff-api.md` for settings keys (including the on-call doctor), letterhead upload, hold "
        "rules and partner pharmacies. "
        "Done when: the guide covers E15-S11-AC1.",
        [1], ["be"])
    s.qa(6, "Automate every E15-S11 criterion",
         "`" + BE_TESTS + "/integration/care/test_document_settings.py` (AC1 letterhead and hold list effective for "
         "the next render, 413 for size and 415 for type; AC2 403 `FEATURE_NOT_IN_PLAN` on the Clinic plan; AC3 audit and "
         + ISO + ") and `" + WEB_E2E + "/document-settings.spec.ts` with a " + A11Y + " (AC3). "
         "Done when: all three criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s12() -> Story:
    s = Story("E15-S12")
    s.t("db", "DB", "db", 1,
        "Register `meter.document_storage_mb` and allow the `document_delivery` purpose",
        "Insert `meter.document_storage_mb` (code from the data LLD meter catalogue, Proposed there) into "
        "`platform.features` in a platform-branch revision with a downgrade, and widen the `messages.purpose` CHECK "
        "(E14-S10-T01) with `document_delivery`. Delivered documents are `meter.whatsapp_message` or "
        "`meter.sms_segment` events with that purpose; no separate document meter exists. `usage_events` stays "
        "append-only (E05-S07-T01). "
        "Done when: E15-S12-AC1, AC2 and AC4 have their meters and ledger rules in place.",
        [1, 2, 4], ["E05-S07-T01", "E14-S10:db"])
    s.t("be", "BE", "be", 4,
        "Carry the `document_delivery` purpose and document type into each message's one usage event",
        "Prescription and report sends write purpose `document_delivery` on the send record; the E03-S09 metering "
        "consumer, extended by E14-S10-T02, copies the purpose and the document type (from the delivery behind the "
        "notification) into the attributes of the one usage event it writes; retries with the same message ID add "
        "nothing and there is no per-document charge. The E05 usage page shows document counts and storage by "
        "facility with the date of the last measurement. "
        "Done when: E15-S12-AC1 and AC3 pass in `" + BE_TESTS + "/integration/platform/test_document_metering.py`.",
        [1, 3], ["db", "E15-S04:be", "E15-S06:be", "E14-S10:be"])
    s.t("be-storage", "BE", "be", 4,
        "Measure document storage per tenant nightly from S3 object sizes",
        "Job `documents.storage_meter` (LLD 8.5) sums object sizes under the tenant prefix of the documents bucket "
        "and writes one `meter.document_storage_mb` event per tenant and date (idempotency key on tenant and date). "
        "Done when: the job part of E15-S12-AC2 passes in `test_document_metering.py` against a local S3 fake.",
        [2], ["db", "P4-S03-T02"])
    s.t("ops", "OPS", "ops", 4,
        "Turn on S3 Inventory for the documents bucket in staging and compare it with the meter",
        "In `infrastructure/terraform`, enable a daily S3 Inventory report for the documents bucket into a reports "
        "bucket in `ap-south-1` with SSE-KMS, and a check that compares a sample of the inventory with the nightly "
        "figure and alerts above 1%; the comparison runs in staging, where QA attaches the inventory report. "
        "Done when: E15-S12-AC2 is shown within 1% on staging.",
        [2], ["be-storage", "P1-S05-T01"])
    s.t("sec", "SEC", "sec", 1,
        "Review document metering for one event per message and tenant scope",
        "Verifies CTL-16 (tenant B sees none of tenant A's events), CTL-18 (tenant prefix sums only) and CTL-24 "
        "(one event per provider message ID, no per-document charge). "
        "Done when: E15-S12-AC1 and AC4 are confirmed.",
        [1, 4], ["be"])
    s.qa(4, "Automate every E15-S12 criterion",
         "`" + BE_TESTS + "/integration/platform/test_document_metering.py`: AC1 one message event with purpose "
         "`document_delivery` and document type, retries add nothing, AC2 nightly figure against the staging inventory "
         "sample within 1% with the report attached, AC3 usage page by facility with the measurement date, AC4 "
         "UPDATE and DELETE refused and " + ISO + ". "
         "Done when: all four criteria pass (AC2 on staging).",
         ["be", "ops", "sec"])
    return s


STORIES = [s09, s10, s11, s12]
