"""E18 Feedback, complaints and verified doctor ratings (R1, scorecards R2)."""

from common import A11Y, A11Y_PATIENT, PW_PATIENT, PW_WEB, QA_BASE, Epic

EPIC = Epic("E18")
ENG = "apps/backend/src/clinic/engagement"

# ---------------------------------------------------------------- S01 survey
s = EPIC.story("S01")
s.t("db", "DB", "DB", 4,
    "Create `survey_invitations`, append-only `survey_responses` and `survey_response_exclusions`",
    f"Alembic revision in the 0023 engagement group (`apps/backend/migrations/versions/`): "
    f"`survey_invitations`, `survey_responses` and `survey_response_exclusions` as in data LLD 3.11, "
    f"RLS T1 with FORCE, indexes leading with `tenant_id`. `survey_responses` is profile A with "
    f"template T5 (no UPDATE or DELETE for `clinic_app`), so a response is final once stored, and "
    f"`ux_survey_responses_invitation` refuses a second response for the same visit (E18-S01-AC3). "
    f"`answers_doc` holds the four 1-5 answers keyed by question key; `comment_ct` is encrypted per "
    f"tenant. `survey_response_exclusions` (reason, `excluded_by`, one per response, T5) is born "
    f"final here for E18-S08-AC5, so a moderated rating is left out without editing the response. "
    f"Reversible downgrade. Done when: AC3 and AC6 storage rules hold in "
    f"`apps/backend/tests/integration/engagement/test_survey_schema.py` (one response per "
    f"invitation, UPDATE and DELETE refused with 42501, tenant B insert refused) and the cross-tenant "
    f"case is added to `apps/backend/tests/integration/isolation/`.",
    [3, 6], ["E18-S09:db", "P2-S04"])
s.t("be", "BE", "BE", 8,
    "Schedule one survey per completed visit with quiet hours and one reminder",
    f"`{ENG}/app/surveys.py` and the `surveys.dispatch` job in `{ENG}/jobs.py` (backend LLD 8.5, "
    f"every 15 minutes per tenant). Handle `appointment.attended` with outcome completed: create one "
    f"`survey_invitations` row per appointment with due time = completion + tenant delay "
    f"(`surveys.delay_hours`), deferred out of the tenant quiet hours 21:00-08:00 through "
    f"`notifications.not_before` (P4-S08). The eligibility function takes only completion, channel "
    f"reachability and the patient's age as inputs, so sentiment, rating history and complaint "
    f"history cannot influence it; a patient under 18 is invited only when `consent_records` holds a "
    f"current purpose `survey` consent given by a guardian (`actor_kind = 'guardian'`, "
    f"`on_behalf_of_minor = true`, recorded through E06-S07; DPDP Act s.9, Rule 10), as backend LLD "
    f"8.5 `surveys.dispatch` does. No-show and cancelled appointments are skipped. Exactly one "
    f"reminder after 24 hours without a response (`reminder_sent_at`), then nothing. Language from "
    f"the account holder's locale. Done when: AC1, AC2 and AC4 pass in "
    f"`apps/backend/tests/unit/engagement/test_survey_dispatch.py` (18:30 completion + 2 h -> 08:00 "
    f"next day in the tenant zone; eligibility signature test; a 15-year-old with and without "
    f"guardian survey consent) and `apps/backend/tests/integration/engagement/test_survey_dispatch.py` "
    f"with RLS on.",
    [1, 2, 4], [":db", "P4-S03", "P4-S08-T01", "P2-S09", "E06-S07"])
s.t("int", "INT", "INT", 6,
    "Send the survey as a WhatsApp utility template and Flow, retried with no SMS fallback",
    "Survey message through `channels.contracts.Outbound.send` as `notifications` kind `survey` "
    "with `fallback_chain = {whatsapp}` only, a utility template per language (E03-S04) and a "
    "WhatsApp Flow with the 4 scale questions and an optional comment, served by the Flows data "
    "endpoint (backend LLD 10.2, BE-21). A template lint in "
    "`apps/backend/src/clinic/channels/whatsapp/templates.py` refuses survey texts that mention "
    "discounts, points, cashback, rewards or other incentives. Meta timeout or 5xx: the `meta.send` "
    "CallPolicy retries 3 times with backoff, then the send is dropped and marked failed (no SMS). "
    "Done when: AC1, AC5 and AC6 (send path) pass in "
    "`apps/backend/tests/integration/channels/test_survey_send.py` against a fake Meta adapter "
    "returning 5xx and timeouts.",
    [1, 5, 6], [":be", "E03-S04", "P4-S07", "P4-S05"])
s.t("resp", "BE", "BE", 6,
    "Store one final survey response per appointment, audited without comment text",
    f"`{ENG}/app/surveys.py:submit_response`, called by the Flow completion handler: one "
    f"`survey_responses` row keyed to the invitation and appointment, final on submission; a second "
    f"submission for the same visit is not stored (the unique key refuses it, the service answers 409 "
    f"`CONFLICT` with reason `already_recorded`) and the Flow tells the patient their answer was "
    f"already recorded. Comment encrypted with the tenant data key; branch, department and doctor "
    f"copied from the appointment. Emits `survey.answered` with the score band. Writes audit "
    f"`survey.response` with appointment but never the comment text. Tenant comes from the channel "
    f"route of the Flow, never from the payload. Done when: AC3 and AC6 pass in "
    f"`apps/backend/tests/integration/engagement/test_survey_response.py` (second submission not "
    f"stored and the already-recorded message shown, audit row has no comment, tenant B context sees "
    f"nothing).",
    [3, 6], [":db", ":int"])
s.t("sec", "SEC", "SEC", 2,
    "Review survey data handling: encryption, append-only storage, minors' consent, neutrality",
    "Security review of the S01 change set: comment encryption and key version (verifies CTL-39), "
    "append-only responses and RLS with cross-tenant tests (CTL-16, CTL-24), minors invited only "
    "with guardian survey consent (CTL-44), ratings only from completed visits and no incentive text "
    "(CTL-26), patient message hygiene in the template and Flow (CTL-37), and that logs and audit "
    "rows carry no comment text or full phone number. Findings filed against the story. Done when: "
    "the review note in the PR lists each control as verified for AC2, AC3, AC5 and AC6 with no open "
    "high finding.",
    [2, 3, 5, 6], [":resp", ":int"])
s.qa(6, "Automate E18-S01 acceptance tests for survey dispatch, sending and responses",
     f"{QA_BASE}: quiet-hours scheduling with a frozen clock in the tenant zone, no survey for "
     f"no-show and cancelled, eligibility depends only on completion, channel and age, an under-18 "
     f"patient invited only with guardian survey consent, one final response per appointment with "
     f"the second submission not stored and the patient told, UPDATE and DELETE refused, exactly "
     f"one reminder, incentive lint on every template language, 3 retries then drop "
     f"with no SMS against a fake Meta adapter, audit `survey.response` without comment, tenant B "
     f"isolation. Done when: AC1-AC6 are automated and green in CI.",
     [":resp", ":int", ":be"])

# ---------------------------------------------------------------- S02 complaints
s = EPIC.story("S02")
s.t("be", "BE", "BE", 8,
    "Open complaint tickets from desk, phone, chat and patient app with tenant deadlines",
    f"`{ENG}/app/complaints.py:open_complaint` and routes `POST /api/v1/complaints` (FD, CCA, QA; "
    f"Idempotency-Key) and `POST`/`GET /api/patient/v1/complaints` (OTP session, backend LLD 7.4). "
    f"Reference from the per-tenant `tenant_counters` row (counter complaint, prefix CMP), for "
    f"example `CMP-000045`; acknowledgement and "
    f"resolution deadlines copied from the tenant feedback settings at creation; channel, staff actor "
    f"and preferred contact recorded; description encrypted. Emits `complaint.opened` through the "
    f"outbox; the acknowledgement states reference and deadlines in the patient's language. Handles "
    f"`survey.answered` with a 1 or 2 answer by offering Raise a complaint after the rating is stored. "
    f"Audit `complaint.create`; another tenant's ticket returns 404 `NOT_FOUND`. Done when: AC1, AC2, "
    f"AC3, AC5 and AC6 (audit) pass in `apps/backend/tests/integration/engagement/test_complaints_open.py` "
    f"including the cross-tenant case.",
    [1, 2, 3, 5, 6], ["E18-S04:db", "E18-S09:be", "E18-S01:resp", "P4-S01", "P2-S02", "P8-S03"])
s.t("ai", "AI", "AI", 6,
    "Route complaint intent in chat to the `raise_complaint` tool with a no-AI fallback",
    "In `apps/backend/src/clinic/assistant/`: deterministic complaint-phrase rule in the input guard "
    "(backend LLD 9.2 step 4) and the `raise_complaint` tool in `tools/` (9.5) inside the handoff "
    "subgraph, at most one ticket per conversation per hour; the reply with reference and deadlines "
    "is rendered by code. When Vertex AI times out or errors, the turn renders the Complaint button "
    "so the ticket can still be created without AI. Questions on how to complain return the tenant's "
    "approved procedure text in the patient's language (no model). Done when: AC1, AC4 (chat path) "
    "and AC7 pass in `apps/backend/tests/integration/assistant/test_complaint_routing.py` with a fake "
    "model that times out, and the injection and routing eval suites stay green.",
    [1, 4, 7], [":be", "E10-S01", "E10-S05", "P6-S06"])
s.t("int", "INT", "INT", 4,
    "Add the WhatsApp Complaint button and the low-score complaint offer",
    "`apps/backend/src/clinic/channels/whatsapp/`: a Complaint quick-reply button mapped to the "
    "complaint action without a model call, the acknowledgement utility template `complaint_ack` per "
    "language (E03-S04), and the low-score offer message sent after a 1 or 2 survey answer that never "
    "replaces or edits the stored rating. Done when: AC1, AC3 and AC7 pass in "
    "`apps/backend/tests/integration/channels/test_complaint_buttons.py` against the fake Meta "
    "adapter.",
    [1, 3, 7], [":be", "E03-S04"])
s.t("fe", "FE", "FE", 2,
    "Add complaint API client calls and query hooks for the staff and patient apps",
    "`packages/api-client` methods for `POST /api/v1/complaints`, `POST`/`GET "
    "/api/patient/v1/complaints` and the procedure text; TanStack Query hooks in "
    "`apps/web/features/complaints/api.ts` and `apps/patient/features/complaints/api.ts` with "
    "Idempotency-Key per submit and RFC 9457 field-error mapping. Done when: AC2 and AC4 data paths "
    "are covered by Vitest tests in `apps/web/tests/unit/complaints-api.test.ts`.",
    [2, 4], [":be"])
s.t("ui", "FE", "UI", 4,
    "Build the accessible desk complaint form in the staff console",
    f"`apps/web/app/(staff)/complaints/new/page.tsx` and `apps/web/features/complaints/complaint-form.tsx` "
    f"per the slotsense-design skill: channel (phone or desk), patient lookup, preferred contact, "
    f"category from the tenant list, description; shows the reference and deadlines after save. "
    f"Meets {A11Y}. Done when: AC2 and AC6 pass in a Playwright spec "
    f"`apps/web/tests/e2e/complaints-new.spec.ts` with axe-core in English (staff Hindi from R2), "
    f"and the manual NVDA and TalkBack pass is recorded for the release.",
    [2, 6], [":fe"])
s.t("uip", "FE", "UI", 4,
    "Build the patient complaint page and the complaints procedure page",
    f"`apps/patient/app/[lang]/complaints/new/page.tsx` (OTP session) and "
    f"`apps/patient/app/[lang]/complaints/procedure/page.tsx`: raise a complaint, show the response "
    f"deadline, and show the hospital's complaint procedure and deadlines in the patient's language "
    f"from tenant texts (`translation_strings`), linked from the app footer (PRE.7.d, PRE.1.h). "
    f"Meets {A11Y_PATIENT}. Done when: AC1 (web path) and AC4 pass in "
    f"`apps/patient/tests/e2e/complaints.spec.ts` in English and Hindi.",
    [1, 4], [":fe", "P8-S01", "P8-S01-T05"])
s.t("sec", "SEC", "SEC", 2,
    "Review complaint intake for health data, OTP and isolation",
    "Review the S02 change set: complaint text encrypted (verifies CTL-39), patient endpoints need "
    "the OTP session (CTL-13), object checks return 404 across tenants (CTL-15, CTL-16), the "
    "one-per-hour tool limit (CTL-26), and the AI fallback keeps the emergency filter first (CTL-47). "
    "Done when: the review note lists these controls as verified for AC1, AC5 and AC7 with no open "
    "high finding.",
    [1, 5, 7], [":be", ":ai"])
s.t("doc", "DOC", "BE", 2,
    "Document the patient complaint endpoints and the desk complaint endpoint",
    "Add `POST`/`GET /api/patient/v1/complaints` to a new `docs/api/patient-api.md` and "
    "`POST /api/v1/complaints` to `docs/api/staff-api.md`: request, response with reference and "
    "deadlines, problem codes (`NOT_FOUND`, `VALIDATION_ERROR`, `IDEMPOTENCY_CONFLICT`). Done when: "
    "the docs match the generated OpenAPI for AC1 and AC2 and pass the repo's markdown link check.",
    [1, 2], [":be"])
s.qa(6, "Automate E18-S02 acceptance tests across chat, desk, survey and patient app",
     f"{QA_BASE}; {PW_WEB} for the desk form (keyboard, contrast and axe in English; staff Hindi "
     f"from R2) and {PW_PATIENT} for the patient page and procedure in English and Hindi. Cases: "
     f"reference in the per-tenant `CMP-000045` format, WhatsApp complaint intent and button, desk phone complaint "
     f"fields, low-score offer without changing the rating, procedure in the patient's language, "
     f"tenant B ticket 404, audit `complaint.create`, Vertex timeout still creates a ticket. Done "
     f"when: AC1-AC7 are automated and green in CI.",
     [":ui", ":uip", ":int", ":ai"])

# ---------------------------------------------------------------- S03 AI tagging
s = EPIC.story("S03")
s.t("ai", "AI", "AI", 8,
    "Add the `complaint_tags` AI task with redaction, suggested topics and an acknowledgement draft",
    "Prompt `apps/backend/src/clinic/assistant/prompts/complaint_tags/v1.md` with manifest entry "
    "(9.9) and the `complaint_tags` task in `assistant/app/ai_tasks.py` on the `ai-batch` queue "
    "(flash-lite, 8 s budget, backend LLD 9.1). Presidio redaction before the call and the trace "
    "(P6-S03). Structured output: topics from the tenant list only (billing, waiting, staff "
    "behaviour, clinical, facility) and an acknowledgement draft; the schema has no severity or harm "
    "field. Results stored in `complaints.suggested_tags` with `tags_model` and `tags_prompt_version`. "
    "Timeout: the ticket stays untagged and is listed as Needs tagging. Complaint topic cases added to "
    "the AI tasks evaluation suite (9.12). Done when: AC1, AC3 (draft only) and AC4 pass in "
    "`apps/backend/tests/integration/assistant/test_complaint_tags.py` with a fake model, and the "
    "complaint topic eval meets the tenant threshold in CI.",
    [1, 3, 4], ["E18-S02:be", "E18-S04:db", "P6-S02", "P6-S03", "P6-S05", "P6-S06"])
s.t("be", "BE", "BE", 8,
    "Add deterministic red-flag escalation, staff triage and send-on-tap acknowledgement",
    f"`{ENG}/domain/red_flags.py`: tenant keyword list (death, medication error, abuse, legal "
    f"threat, media) in every enabled language, run at creation independently of the AI, sets "
    f"`is_red_flag` and escalates to the quality head at once (in-app and email). Triage via "
    f"`PATCH /api/v1/complaints/{{complaint_id}}` with If-Match: confirm or change tags, set "
    f"`severity` and `harm` (empty until a person sets them); audit `complaint.triage` records "
    f"suggested and confirmed values and the actor. `POST /api/v1/complaints/{{complaint_id}}/acknowledgement` "
    f"sends the edited draft only on a staff tap. Another tenant's ticket returns 404. Done when: "
    f"AC2, AC3 and AC6 pass in `apps/backend/tests/integration/engagement/test_complaint_triage.py` "
    f"with the cross-tenant case.",
    [2, 3, 6], [":ai", "E18-S04:db"])
s.t("kappa", "BE", "BE", 4,
    "Compute monthly tag agreement (Cohen's kappa) per tenant with model and prompt version",
    f"`complaints.tag_agreement` monthly job in `{ENG}/jobs.py` (backend LLD 8.5): kappa between "
    f"`suggested_tags` and confirmed `theme_tags` for the tenant's month, stored in "
    f"`complaint_tag_agreement` (data LLD 3.11: `period_month`, `model`, `prompt_version`, `n`, "
    f"`kappa` NULL when N is too small, one row per month, model and prompt version), served by "
    f"`GET /api/v1/complaints/tag-agreement`. Done when: AC5 passes in "
    f"`apps/backend/tests/unit/engagement/test_kappa.py` (known-answer cases) and "
    f"`apps/backend/tests/integration/engagement/test_tag_agreement_job.py`.",
    [5], [":be"])
s.t("fe", "FE", "FE", 2,
    "Add triage, acknowledgement and tag-agreement hooks",
    "`apps/web/features/complaints/api.ts`: hooks for triage PATCH with ETag/If-Match, send "
    "acknowledgement, Needs tagging filter and tag agreement; 412 and 409 mapped to a reload prompt. "
    "Done when: AC6 data paths are covered by Vitest tests in `apps/web/tests/unit/`.",
    [6], [":be", ":kappa"])
s.t("ui", "FE", "UI", 8,
    "Build the complaint triage panel with Suggested labels and staff-set severity",
    f"`apps/web/features/complaints/triage-panel.tsx` on `apps/web/app/(staff)/complaints/[id]/page.tsx`: "
    f"topic chips labelled Suggested, confirm or change, severity and harm selects empty by default, "
    f"editable acknowledgement draft with an explicit Send button, Needs tagging list filter, and a "
    f"tag agreement card with model and prompt version. Meets {A11Y}. Done when: AC1, AC3, AC4, AC5 "
    f"and AC6 pass in `apps/web/tests/e2e/complaint-triage.spec.ts` with axe-core.",
    [1, 3, 4, 5, 6], [":fe"])
s.t("sec", "SEC", "SEC", 3,
    "Review AI complaint tagging for redaction, approval and deterministic escalation",
    "Review: redaction before the model and Langfuse (verifies CTL-46, CTL-54), no AI text reaches a "
    "patient without a staff Send (CTL-49), red-flag escalation is deterministic and cannot be "
    "lowered by the model (CTL-47), output schema cannot set severity (OWASP LLM 2025 LLM05). Done "
    "when: the review note marks these controls verified for AC1, AC2 and AC3 with no open high "
    "finding.",
    [1, 2, 3], [":ai", ":be"])
s.qa(6, "Automate E18-S03 acceptance tests for tagging, red flags, drafts and kappa",
     f"{QA_BASE}; {PW_WEB}. Cases: Suggested topics with empty severity, red-flag keywords per "
     f"language escalate whatever the model says, draft sent only on tap, 8 s timeout lists the "
     f"ticket as Needs tagging, kappa with model and prompt version, audit `complaint.triage`, "
     f"tenant B 404, triage panel keyboard, contrast and axe checks in English (staff Hindi from R2). "
     f"Done when: AC1-AC6 are automated "
     f"and green in CI.",
     [":ui", ":kappa"])

# ---------------------------------------------------------------- S04 closure tracking
s = EPIC.story("S04")
s.t("db", "DB", "DB", 4,
    "Create `complaints`, `complaint_events` and `complaint_tag_agreement` born final",
    "Alembic revision in the 0023 engagement group: `complaints` (including `severity` and `harm` "
    "set by staff only, `preferred_contact`, `tags_model`, `tags_prompt_version`), `complaint_events` "
    "and `complaint_tag_agreement`, all as in data LLD 3.11, with RLS T1 with FORCE (T5 on "
    "`complaint_events`), `ix_complaints_open`, `ck_complaints_closed` and "
    "`uq_complaint_tag_agreement_cell`. Reversible. Done when: "
    "AC1 and AC3 storage rules hold in `apps/backend/tests/integration/engagement/test_complaint_schema.py` "
    "(closure needs note and resolved time, events append-only, tenant B insert fails 42501).",
    [1, 3], ["P2-S04"])
s.t("timers", "BE", "BE", 8,
    "Start acknowledgement and resolution timers and escalate through the tenant matrix",
    f"`{ENG}/app/complaints.py`: on creation write `scheduled_jobs` rows `complaint_ack_deadline` "
    f"and `complaint_resolve_deadline` in the same transaction (backend LLD 8.5, BE-11); owner "
    f"assignment via `PATCH /api/v1/complaints/{{complaint_id}}`; acknowledge action; the "
    f"`timers.fire_due` handler escalates to level 1 of the tenant matrix at the first breach and "
    f"level 2 at the next, each by in-app alert and email, recorded in `complaint_events`. "
    f"`GET /api/v1/complaints` returns time left per ticket. Done when: AC1 and AC2 pass in "
    f"`apps/backend/tests/integration/engagement/test_complaint_timers.py` with a frozen clock.",
    [1, 2], [":db", "E18-S02:be", "P4-S08"])
s.t("close", "BE", "BE", 6,
    "Close complaints with a mandatory note and patient message, and reopen on reply within 14 days",
    f"`POST /api/v1/complaints/{{complaint_id}}/close`: resolution note and Patient informed are "
    f"mandatory (422 `VALIDATION_ERROR` naming the field), the patient gets a closure message in "
    f"their language (`notifications` kind `complaint_update`) with a Not resolved button, audit "
    f"`complaint.close` with actor and time. A Not resolved reply within 14 days reopens the ticket "
    f"with its history. Another tenant's ticket ID returns 404. Done when: AC3 and AC4 pass in "
    f"`apps/backend/tests/integration/engagement/test_complaint_close.py` including the cross-tenant "
    f"case.",
    [3, 4], [":timers", "P4-S07"])
s.t("fe", "FE", "FE", 2,
    "Add complaints board hooks with time-left refresh and ETag writes",
    "`apps/web/features/complaints/api.ts`: list with cursor pagination and filters, detail, assign, "
    "acknowledge, escalate and close mutations with If-Match; time left recomputed client-side "
    "between refreshes. Done when: AC1 and AC3 data paths are covered by Vitest tests.",
    [1, 3], [":close"])
s.t("ui", "FE", "UI", 8,
    "Build the complaints board and ticket timeline",
    f"`apps/web/app/(staff)/complaints/page.tsx` and `[id]/page.tsx`: time left as text, escalation "
    f"level, owner assignment, timeline from `complaint_events`, close dialog with mandatory note and "
    f"Patient informed. Meets {A11Y}. Done when: AC1-AC5 screen paths pass in "
    f"`apps/web/tests/e2e/complaints-board.spec.ts` with axe-core.",
    [1, 2, 3, 4, 5], [":fe"])
s.t("sec", "SEC", "SEC", 2,
    "Review complaint tracking for health data and patient messages",
    "Review: complaint and closure text encrypted (verifies CTL-39), object checks 404 (CTL-15, "
    "CTL-16), closure message content (CTL-37), audit fields without clinical text (CTL-57). Done "
    "when: the review note marks these verified for AC3 and AC4 with no open high finding.",
    [3, 4], [":close"])
s.qa(6, "Automate E18-S04 acceptance tests for timers, escalation, closure and reopen",
     f"{QA_BASE}; {PW_WEB}. Cases: timers from creation with a frozen clock, level 1 then level 2 "
     f"escalation by in-app and email, mandatory closure fields, closure message language, audit "
     f"`complaint.close`, reopen within 14 days and not after, tenant B 404, board keyboard, "
     f"contrast and axe checks in English (staff Hindi from R2). Done when: AC1-AC5 are automated "
     f"and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S05 CAPA
s = EPIC.story("S05")
s.t("db", "DB", "DB", 3,
    "Create `capa_actions` with root cause, action and effectiveness fields",
    "Alembic revision in the 0023 group: `capa_actions` as in data LLD 3.11, including "
    "`root_cause`, `action_description` and `effectiveness_note` (no patient data); links through "
    "`complaints.capa_action_id`. RLS T1 with FORCE; reversible. Done when: AC1 "
    "and AC3 storage holds in `apps/backend/tests/integration/engagement/test_capa_schema.py` with "
    "the tenant B insert refused.",
    [1, 3], ["E18-S04:db"])
s.t("be", "BE", "BE", 6,
    "Create, track and close CAPAs linked to complaints, with a daily overdue job",
    f"`{ENG}/app/capa.py` and routes `GET`/`POST /api/v1/capa`, `PATCH /api/v1/capa/{{capa_id}}`, "
    f"`POST /api/v1/capa/{{capa_id}}/close` (QA role): create from selected complaints of the same "
    f"tenant (others 404) with root cause, action, owner, due date and effectiveness check; closing "
    f"records the check and writes audit `capa.close`; the `capa.overdue` daily job (backend LLD "
    f"8.5) marks Overdue and alerts owner and coordinator once per CAPA per day. Done when: AC1-AC3 "
    f"and the AC4 404 case pass in `apps/backend/tests/integration/engagement/test_capa.py`.",
    [1, 2, 3, 4], [":db", "E18-S04:close"])
s.t("fe", "FE", "FE", 2,
    "Add CAPA API hooks",
    "`apps/web/features/capa/api.ts`: list, create from selected complaints, update with If-Match "
    "and close. Done when: AC1 data paths are covered by Vitest tests.",
    [1], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the CAPA log screen",
    f"`apps/web/app/(staff)/capa/page.tsx`: create from complaints selected on the board, fields for "
    f"root cause, action, owner, due date and effectiveness check, Overdue shown as text, close with "
    f"effectiveness note. Meets {A11Y}. Done when: AC1, AC2 and AC4 pass in "
    f"`apps/web/tests/e2e/capa.spec.ts` with axe-core.",
    [1, 2, 4], [":fe"])
s.qa(4, "Automate E18-S05 acceptance tests for CAPA",
     f"{QA_BASE}; {PW_WEB}. Cases: CAPA from 3 cardiology waiting-time complaints, overdue alert "
     f"once per day, closure audit `capa.close` and appearance in the PRE.7 data, tenant B 404, "
     f"keyboard, contrast and axe checks in English (staff Hindi from R2). Done when: AC1-AC4 are "
     f"automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S06 PRE.7 report
s = EPIC.story("S06")
s.t("be", "BE", "BE", 8,
    "Compute the monthly PRE.7 report per branch with branch scoping",
    f"`{ENG}/app/pre7_report.py` and `GET /api/v1/feedback/reports/pre7?month=&branch_id=`: survey volume "
    f"and response rate (`survey_invitations`, `survey_responses`), complaint counts, ageing, share "
    f"within each deadline, themes by department and CAPA status, per branch, from aggregate queries "
    f"only. Branch admins are limited to their own branch (P3-S05 scopes); another tenant's branch ID "
    f"returns 404. Done when: AC1, AC3 and the AC4 404 case pass in "
    f"`apps/backend/tests/integration/engagement/test_pre7_report.py` with seeded data per branch.",
    [1, 3, 4], ["E18-S04:close", "E18-S05:be", "E18-S01:resp", "P3-S05"])
s.t("export", "BE", "BE", 6,
    "Export the PRE.7 report as CSV and PDF with definitions and no personal data",
    "`GET /api/v1/feedback/reports/pre7/export?format=csv|pdf`: files streamed as attachments (no stored "
    "copy, because `export_jobs` and `documents` arrive in later releases), carrying the metric "
    "definitions and data-as-of time, aggregate rows only, no patient names or phone numbers. Each "
    "export writes audit `report.export`. Done when: AC2 and AC4 (audit) pass in "
    "`apps/backend/tests/integration/engagement/test_pre7_export.py`, which scans the files for "
    "names and phone patterns.",
    [2, 4], [":be"])
s.t("defs", "DOC", "COMP", 3,
    "Write the PRE.7 metric definitions against NABH 6th edition PRE.7 a-f",
    "Definitions for response rate, ageing buckets, within-deadline share, themes and CAPA status, "
    "mapped to PRE.7 a-f and PRE.1.h, in `docs/compliance/nabh-pre7-report.md` and the i18n strings "
    "used on the report and in exports; the deadline defaults (`complaints.ack_hours` 24 and "
    "`complaints.resolve_days` 7, E18-S04-AC1 and notes, Proposed) are labelled hospital-editable "
    "(NABH sets no numeric time frame). Done when: AC2 definitions text is reviewed and referenced by "
    "the export code.",
    [2], [])
s.t("fe", "FE", "FE", 2,
    "Add PRE.7 report and export hooks",
    "`apps/web/features/reports/api.ts`: report query keyed by tenant, branch and month; export "
    "download with filename from Content-Disposition. Done when: AC1 and AC2 data paths are covered "
    "by Vitest tests.",
    [1, 2], [":export"])
s.t("ui", "FE", "UI", 6,
    "Build the PRE.7 report screen with table alternatives and exports",
    f"`apps/web/app/(staff)/feedback/pre7/page.tsx` (route `/feedback/pre7`; `/reports` is the lab "
    f"and radiology list): month and branch pickers (branch admins see only their branch), sections "
    f"per PRE.7 element, every chart with a data table, CSV and PDF export buttons, data-as-of time. "
    f"Meets {A11Y}. Done when: AC1, AC3 and AC4 pass in `apps/web/tests/e2e/pre7-report.spec.ts` with "
    f"axe-core.",
    [1, 3, 4], [":fe"])
s.t("sec", "SEC", "SEC", 2,
    "Review PRE.7 exports for data minimisation and branch scope",
    "Review: exports contain aggregates only (verifies CTL-42), branch and tenant scoping (CTL-15, "
    "CTL-16), export audit (CTL-57). Done when: the review note marks these verified for AC2, AC3 "
    "and AC4 with no open high finding.",
    [2, 3, 4], [":export"])
s.qa(4, "Automate E18-S06 acceptance tests for the PRE.7 report",
     f"{QA_BASE}; {PW_WEB}. Cases: every PRE.7 figure against seeded data, CSV and PDF content with "
     f"definitions and as-of time and no names or phones, branch admin sees only branch X, tenant B "
     f"branch 404, audit `report.export`, keyboard, contrast and axe checks in English (staff Hindi "
     f"from R2). Done when: AC1-AC4 are automated and green in CI.",
     [":ui", ":export"])

# ---------------------------------------------------------------- S07 scorecards (R2)
s = EPIC.story("S07")
s.t("db", "DB", "DB", 2,
    "Add scorecard indexes, the comment-view permission and the scorecard plan feature",
    "Alembic revision: `ix_survey_responses_branch (tenant_id, branch_id, created_at)`; seed "
    "permission `feedback.comment_view` in `role_permissions` for the Quality and NABH coordinator "
    "role template; platform-branch seed of feature `F18.scorecards` in `plan_features` for Hospital "
    "and Hospital chain plans. Reversible. Done when: AC3 and AC4 prerequisites hold in "
    "`apps/backend/tests/integration/engagement/test_scorecard_schema.py`.",
    [3, 4], ["E18-S01:db", "P3-S05-T01", "P2-S07-T01"])
s.t("be", "BE", "BE", 8,
    "Serve doctor and branch scorecards with small-sample suppression and audited comment views",
    f"`{ENG}/app/scorecards.py`, `GET /api/v1/scorecards` (backend LLD 7.3) and "
    f"`GET /api/v1/survey-responses?doctor_id=&include=comments`: per dimension mean, 1-5 "
    f"distribution, N and period from verified responses (responses with a "
    f"`survey_response_exclusions` row left out); suppressed with "
    f"Not enough responses (12 of 20) below the tenant minimum (new setting "
    f"`scorecards.min_responses`, default 20, range 5-100); a doctor sees only their own scorecard; comments only "
    f"with `feedback.comment_view`, each view audited as `feedback.comment_view`; "
    f"`Entitlements.require('F18.scorecards')` returns 403 `FEATURE_NOT_IN_PLAN`; another tenant's "
    f"doctor ID returns 404. Done when: AC1-AC5 API paths "
    f"pass in `apps/backend/tests/integration/engagement/test_scorecards.py`.",
    [1, 2, 3, 4, 5], [":db", "E18-S01:resp"])
s.t("fe", "FE", "FE", 2,
    "Add scorecard and comment hooks with role-aware queries",
    "`apps/web/features/feedback/api.ts`: scorecards query, comments query only when the session has "
    "`feedback.comment_view`; FEATURE_NOT_IN_PLAN hides the section. Done when: AC3 and AC4 data "
    "paths are covered by Vitest tests.",
    [3, 4], [":be"])
s.t("ui", "FE", "UI", 8,
    "Build the feedback scorecards screen with charts, tables and suppression messages",
    f"`apps/web/app/(staff)/feedback/page.tsx`: doctor and branch scorecards, distribution chart "
    f"with a table alternative, N and period, Not enough responses message, comments panel only for "
    f"quality roles. Meets {A11Y}. Done when: AC1, AC2, AC3 and AC5 pass in "
    f"`apps/web/tests/e2e/scorecards.spec.ts` with axe-core.",
    [1, 2, 3, 5], [":fe"])
s.t("sec", "SEC", "SEC", 2,
    "Review scorecard comment access, plan gate and audit",
    "Review: comment access by permission and audit on every view (verifies CTL-15, CTL-57), plan "
    "gate (CTL-03), ratings only from completed visits (CTL-26), tenant isolation (CTL-16). Done "
    "when: the review note marks these verified for AC3, AC4 and AC5 with no open high finding.",
    [3, 4, 5], [":be"])
s.t("doc", "DOC", "BE", 1,
    "Document the scorecard minimum-responses tenant setting and endpoints",
    "Add `scorecards.min_responses` (default 20) to the tenant settings reference "
    "`docs/operations/tenant-settings.md` and the scorecard endpoints to `docs/api/staff-api.md`. "
    "Done when: AC2 suppression rule and its setting are documented.",
    [2], [":be"])
s.qa(6, "Automate E18-S07 acceptance tests for scorecards",
     f"{QA_BASE}; {PW_WEB}. Cases: Dr Rao with 34 responses (mean, distribution, N, period), 12 "
     f"responses suppressed, doctor sees own only, comments only for quality roles with audit "
     f"`feedback.comment_view`, Clinic plan 403 FEATURE_NOT_IN_PLAN, tenant B doctor 404, chart "
     f"table alternative, keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC5 "
     f"are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S08 public summaries (R2)
s = EPIC.story("S08")
s.t("be", "BE", "BE", 8,
    "Add opt-in public rating summaries with a checklist, method line and moderation",
    f"`{ENG}/app/public_ratings.py`: branch setting `ratings.public_summaries` (off by default) "
    f"changed through `PUT /api/v1/branches/{{branch_id}}/rating-summaries` only with all four "
    f"checklist answers true, audit `ratings.public_enable` naming the admin. "
    f"`GET /api/patient/v1/doctors/{{slug}}` adds `rating_summary` only when on: structured "
    f"dimension averages, N and the method line with the period; under the minimum it shows Not "
    f"enough ratings. No public endpoint ever returns a comment; `GET /api/patient/v1/doctors` "
    f"ignores any rating sort and carries no rating badge. Moderation "
    f"`POST /api/v1/survey-responses/{{response_id}}/exclusions` writes a `survey_response_exclusions` "
    f"row with a mandatory reason (abuse, personal data, not a patient, other) and `excluded_by`; the "
    f"stored response is never edited or deleted, summaries and scorecards leave it out from their "
    f"next refresh, and audit `rating.remove` records the actor, the reason and the response. Tenant "
    f"from the host only. Done when: AC1-AC6 API paths pass in "
    f"`apps/backend/tests/integration/engagement/test_public_ratings.py`.",
    [1, 2, 3, 4, 5, 6], ["E18-S07:be", "E18-S01:db", "E09-S03", "P8-S02"])
s.t("fe", "FE", "FE", 2,
    "Add rating-summary data fetching in the patient app and the staff toggle hooks",
    "Server-side fetch of `rating_summary` in `apps/patient/features/doctors/` and hooks for the "
    "branch toggle and rating exclusion in `apps/web/features/feedback/api.ts`. Done when: AC2 and AC3 data "
    "paths are covered by Vitest tests.",
    [2, 3], [":be"])
s.t("ui", "FE", "UI", 4,
    "Build the branch opt-in checklist and the rating exclusion action in the staff console",
    "Ratings section in `apps/web/app/(staff)/settings/branches/[branchId]/page.tsx` with the four "
    "checklist items and an off-by-default switch, and an Exclude rating action with a mandatory "
    "reason on `/feedback` that shows the rating as excluded without changing it. Done when: AC2 and "
    "AC5 pass in `apps/web/tests/e2e/public-ratings-admin.spec.ts`.",
    [2, 5], [":fe"])
s.t("uip", "FE", "UI", 4,
    "Show the rating summary on the patient doctor profile",
    f"`apps/patient/app/[lang]/doctors/[slug]/page.tsx`: dimension averages with N and the method "
    f"line, Not enough ratings below the minimum, nothing when off. Meets {A11Y_PATIENT}. Done when: "
    f"AC1, AC3, AC4 and AC6 pass in `apps/patient/tests/e2e/doctor-ratings.spec.ts` with axe-core.",
    [1, 3, 4, 6], [":fe"])
s.t("comp", "DOC", "COMP", 3,
    "Check the opt-in checklist and method line against NMC ethical advertising rules",
    "Review the checklist wording, method line and directory behaviour against NMC Guidelines on "
    "Ethical Advertising (6 Oct 2026) clauses 6.2, 8.1(xii) and 9.4 and record the result in "
    "`docs/compliance/public-rating-summaries.md` with the counsel checklist; flag anything Not "
    "verified. Done when: AC2-AC4 texts are approved in that document.",
    [2, 3, 4], [":be"])
s.t("doc", "DOC", "BE", 1,
    "Document the rating summary in the patient API and the moderation endpoint",
    "Add `rating_summary` to `GET /api/patient/v1/doctors/{slug}` in `docs/api/patient-api.md`, and "
    "the opt-in and exclusion endpoints to `docs/api/staff-api.md`. Done when: AC3 and AC5 contracts "
    "are documented.",
    [3, 5], [":be"])
s.t("sec", "SEC", "SEC", 2,
    "Review public rating exposure for comments, ranking and tenant scoping",
    "Review: no comment in any public response and no rating sort or badge (verifies CTL-26), tenant "
    "resolved from the host (CTL-75), moderation audit (CTL-57). Done when: the review note marks "
    "these verified for AC4, AC5 and AC6 with no open high finding.",
    [4, 5, 6], [":be"])
s.qa(6, "Automate E18-S08 acceptance tests for public rating summaries",
     f"{QA_BASE}; {PW_WEB}; {PW_PATIENT}. Cases: off for a new tenant, checklist enable with audit "
     f"`ratings.public_enable`, method line for 34 visits, no comments and no rating sort on every "
     f"public endpoint, Not enough ratings, exclusion with a mandatory reason that leaves the stored "
     f"response unchanged, drops it from summaries and scorecards after the next refresh and writes "
     f"audit `rating.remove`, only the tenant's own doctors, keyboard, contrast and axe checks in "
     f"English and Hindi. Done when: AC1-AC6 are automated and green in CI.",
     [":ui", ":uip"])

# ---------------------------------------------------------------- S09 settings
s = EPIC.story("S09")
s.t("db", "DB", "DB", 3,
    "Create the versioned `surveys` table for tenant survey questions",
    "Alembic revision opening the 0023 engagement group: `surveys` as in data LLD 3.11 "
    "(`questions_doc`, `delay_hours`, `version_no`, `status`, `ux_surveys_active`), RLS T1 with "
    "FORCE; a new active version per save so invitations keep the version they were sent with. "
    "Reversible. Done when: AC1 versioning holds in "
    "`apps/backend/tests/integration/engagement/test_surveys_schema.py` with the tenant B insert "
    "refused.",
    [1], ["P2-S04"])
s.t("be", "BE", "BE", 6,
    "Add feedback settings: survey questions, delay, complaint deadlines and escalation matrix",
    f"`{ENG}/app/feedback_settings.py` with `GET`/`PUT /api/v1/feedback-settings` and "
    f"`PUT /api/v1/branches/{{branch_id}}/feedback-settings` (QA, CA; If-Match): up to 6 scale "
    f"questions of at most 120 characters (new `surveys` version), `surveys.delay_hours` (0-72, "
    f"default 2), and the complaint keys in `clinic_settings.settings_doc` / "
    f"`branch_settings.overrides_doc` (`complaints.ack_hours` default 24 and `complaints.resolve_days` "
    f"default 7 as E18-S04-AC1 and its notes set them, each at least 1; "
    f"`complaints.escalation_matrix` default branch head then quality "
    f"head; backend LLD 11.5) validated by "
    f"Pydantic; 422 `VALIDATION_ERROR` names the field for text over 120 characters or a 0 deadline. "
    f"New values apply only to surveys and tickets created after saving. Audit "
    f"`feedback.settings_update` with before and after; another tenant's branch returns 404. Done "
    f"when: AC1-AC3 API paths pass in `apps/backend/tests/integration/engagement/test_feedback_settings.py`.",
    [1, 2, 3], [":db", "P2-S06", "P3-S05"])
s.t("fe", "FE", "FE", 2,
    "Add feedback settings hooks with ETag and field-error mapping",
    "`apps/web/features/feedback-settings/api.ts`: query and PUT with If-Match; RFC 9457 "
    "`errors[].pointer` mapped to form fields. Done when: AC2 mapping is covered by Vitest tests.",
    [2], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the feedback settings page",
    f"`apps/web/app/(staff)/settings/feedback/page.tsx`: question editor (max 6, 120-character "
    f"counter), survey delay, acknowledgement and resolution deadlines, escalation levels, branch "
    f"overrides beside tenant defaults. Meets {A11Y}. Done when: AC1-AC3 pass in "
    f"`apps/web/tests/e2e/feedback-settings.spec.ts` with axe-core.",
    [1, 2, 3], [":fe"])
s.t("doc", "DOC", "BE", 2,
    "Document the feedback tenant settings",
    "Create `docs/operations/tenant-settings.md` (tenant settings reference) with the feedback keys, "
    "limits and defaults (`surveys.delay_hours` 2 from backend LLD 11.5; complaint deadlines from "
    "E18-S04-AC1 and notes: "
    "`complaints.ack_hours` 24, `complaints.resolve_days` 7, all hospital-editable), and add the "
    "endpoints to `docs/api/staff-api.md`. Done when: AC1 and AC2 rules are documented.",
    [1, 2], [":be"])
s.qa(4, "Automate E18-S09 acceptance tests for feedback settings",
     f"{QA_BASE}; {PW_WEB}. Cases: 6 questions and 48 h / 10 day deadlines apply only to new surveys "
     f"and tickets, 121-character text and 0 deadline return 422 naming the field, audit "
     f"`feedback.settings_update` before and after, tenant B branch 404, keyboard, contrast and axe "
     f"checks in English (staff Hindi from R2). Done when: AC1-AC3 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S10 metering
s = EPIC.story("S10")
s.t("db", "DB", "DB", 2,
    "Prove the usage ledger refuses changes and serves survey counts by purpose",
    "No new meter: survey messages are counted on `meter.whatsapp_message` with "
    "`attributes.purpose = 'survey'` (data LLD meter catalogue). This task adds the integration test "
    "that UPDATE and DELETE on `usage_events` as `clinic_app` fail with 42501 (T5, E05-S07) and checks "
    "with EXPLAIN that today's per-purpose count for one tenant uses "
    "`ix_usage_events_tenant_id_feature_code_occurred_at`; an extra index is added only if that plan "
    "shows a sequential scan. Done when: AC4 passes in "
    "`apps/backend/tests/integration/platform/test_usage_ledger_append_only.py` and the AC3 query plan "
    "is recorded.",
    [3, 4], ["E05-S07"])
s.t("be", "BE", "BE", 4,
    "Tag the message usage event of survey messages with purpose `survey`",
    "The one usage event per message written by the E03-S09 metering consumer carries tenant, "
    "facility (branch), Meta message ID and `attributes.purpose = 'survey'` for `notifications` of "
    "kind `survey` (invitation and reminder); no separate survey meter or charge exists and a retried "
    "status hits the same idempotency key, so nothing is counted twice. The E05 usage page shows "
    "today's survey counts by purpose read from `usage_events` directly (not the hourly "
    "`usage_rollups`), so they appear within 15 minutes. Done when: AC1-AC3 pass in "
    "`apps/backend/tests/integration/engagement/test_survey_metering.py`.",
    [1, 2, 3], [":db", "E18-S01:int", "E03-S09", "E05-S08"])
s.t("sec", "SEC", "SEC", 2,
    "Review survey metering for idempotency and ledger integrity",
    "Review: one usage event per message with a purpose attribute and no separate charge (verifies "
    "CTL-24), append-only ledger and tenant-scoped usage page (CTL-16). Done when: the review note "
    "marks these verified for AC1, AC2 and AC4.",
    [1, 2, 4], [":be"])
s.qa(3, "Automate E18-S10 acceptance tests for survey metering",
     f"{QA_BASE}. Cases: the one message usage event carries tenant, branch, Meta message ID and "
     f"purpose `survey` with no separate survey event, a retry with the same ID writes nothing, "
     f"today's counts by purpose on the usage page within 15 minutes read from the ledger, UPDATE "
     f"and DELETE refused, tenant B sees no tenant A events. Done when: AC1-AC4 are automated and "
     f"green in CI.",
     [":be"])
