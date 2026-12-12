"""E21 Staff knowledge hub: controlled documents and quoted answers (R2).

Retrieval follows backend LLD 9.11 (final): docling parse, section chunks of 200-600
tokens, `knowledge_chunks.embedding halfvec(768)` with `embedding_model` per row, FTS plus
HNSW fused with RRF k=50, scope columns, quote-and-cite checked by code, or refuse.
"""

from common import A11Y, PW_WEB, QA_BASE, Epic

EPIC = Epic("E21")
KN = "apps/backend/src/clinic/knowledge"

# ---------------------------------------------------------------- S01 register
s = EPIC.story("S01")
s.t("db", "DB", "DB", 3,
    "Add the controlled-register columns and `answer_feedback` after revision 0020",
    "Alembic revision after 0020 (E10-S04-T01 creates `knowledge_documents`, "
    "`knowledge_document_versions`, `knowledge_chunks` and `knowledge_gaps`): add the data LLD 3.9 "
    "columns that revision does not carry, `knowledge_documents.department_id` (scope copied to "
    "`knowledge_chunks.department_id`) and `knowledge_document_versions.rejection_comment` "
    "(E21-S02-AC3), and create `answer_feedback` (profile A, T5; used by E21-S09). Keeps "
    "`uq_knowledge_documents_tenant_id_doc_code` for the duplicate-code refusal. RLS T1 with FORCE on "
    "every knowledge table. Reversible. Done when: AC2 and AC4 storage rules hold in "
    "`apps/backend/tests/integration/knowledge/test_register_schema.py` with the tenant B read "
    "returning nothing.",
    [2, 4], ["E10-S04", "P2-S04"])
s.t("be", "BE", "BE", 8,
    "Register controlled documents with scanned uploads and scoped browse and search",
    f"`{KN}/app/documents.py` with `POST /api/v1/knowledge/documents` (code, title, department, "
    f"branch scope, owner, review cycle; QA, BA; Idempotency-Key) and "
    f"`POST /api/v1/knowledge/documents/{{document_id}}/versions` (backend LLD 7.3): PDF or DOCX up "
    f"to 25 MB by presigned PUT to the quarantine prefix, malware-scanned, a clean file kept under the "
    f"tenant prefix with SSE-KMS and version 1 created as Draft, which emits `kb.version_uploaded` for "
    f"parsing and chunking (9.11 ingest; chunks stay inactive). A failed scan or a file over 25 MB is "
    f"rejected and nothing is kept. A duplicate code returns 409 `CONFLICT` with a New version offer "
    f"in the problem body. `GET /api/v1/knowledge/documents` returns only documents in the caller's "
    f"branch and department scope (P3-S05); another tenant's document ID returns 404. Audit "
    f"`document.create` on every upload. Done when: AC1-AC5 API paths pass in "
    f"`apps/backend/tests/integration/knowledge/test_register.py` with the cross-tenant case.",
    [1, 2, 3, 4, 5], [":db", "E08-S05", "P3-S05"])
s.t("fe", "FE", "FE", 2,
    "Add register hooks with presigned upload and scan status",
    "`apps/web/features/knowledge/api.ts`: register list and search with scope filters, create, "
    "version upload with progress and scan status polling, 409 offer mapped to a New version action. "
    "Done when: AC1 and AC2 data paths are covered by Vitest tests.",
    [1, 2], [":be"])
s.t("ui", "FE", "UI", 8,
    "Build the controlled-document register screen",
    f"`apps/web/app/(staff)/knowledge/documents/page.tsx`: register table with code, version, dates, "
    f"owner and scope, upload dialog, Scanning state until clean, rejection messages, New version "
    f"offer on a duplicate code. Meets {A11Y}. Done when: AC1-AC5 screen paths pass in "
    f"`apps/web/tests/e2e/knowledge-register.spec.ts` with axe-core.",
    [1, 2, 3, 4, 5], [":fe"])
s.t("sec", "SEC", "SEC", 3,
    "Review document uploads and ingestion governance",
    "Review: content-type and size limits with quarantine and scan (verifies CTL-55), ingestion "
    "strips hidden text and records code, version and embedding model (CTL-52), scope checks and "
    "404 (CTL-15, CTL-16), tenant-prefixed keys (CTL-18). Done when: the review note marks these "
    "verified for AC1, AC3 and AC4 with no open high finding.",
    [1, 3, 4], [":be"])
s.qa(6, "Automate E21-S01 acceptance tests for the document register",
     f"{QA_BASE}; {PW_WEB}. Cases: NUR-SOP-014 upload scanned, stored, chunked and Draft v1, "
     f"duplicate code 409 with New version, EICAR and 25 MB + 1 byte rejected with nothing kept, "
     f"branch and department scope, tenant B 404, audit `document.create`, keyboard and axe checks in "
     f"Hindi. Done when: AC1-AC5 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S02 approval workflow
s = EPIC.story("S02")
s.t("be", "BE", "BE", 8,
    "Run the draft, review and approval workflow with step-up and segregation of duties",
    f"`{KN}/app/approvals.py` and the submit, approve and reject routes under "
    f"`/api/v1/knowledge/documents/{{document_id}}/versions/{{version}}` (backend LLD 7.3): approve "
    f"needs a step-up MFA within 5 minutes (P3-S09, else 401 `STEP_UP_REQUIRED`) by a member of the "
    f"department's approver role (E21-S10); the author gets 403 `SEGREGATION_OF_DUTIES` "
    f"(`ck_knowledge_document_versions_four_eyes` as backstop); approval sets Current approved, "
    f"approval date, approver and next review date and emits `kb.version_published`; rejection returns "
    f"the version to Draft with `rejection_comment` visible to the author. Audit `document.submit`, "
    f"`document.approve` and `document.reject` with actor, version and request ID; another tenant's "
    f"document returns 404. Done when: AC1-AC5 API paths pass in "
    f"`apps/backend/tests/integration/knowledge/test_approvals.py`.",
    [1, 2, 3, 4, 5], ["E21-S01:be", "P3-S09"])
s.t("fe", "FE", "FE", 3,
    "Handle step-up re-authentication on approve without losing the form",
    "`apps/web/features/knowledge/approvals-api.ts`: submit, approve and reject mutations; on 401 "
    "STEP_UP_REQUIRED start the re-authentication flow and resume the approval after it. Done when: "
    "AC1 step-up path is covered by Vitest tests.",
    [1], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the version approval screen",
    f"Versions tab on `apps/web/app/(staff)/knowledge/documents/[id]/page.tsx`: submit, approve, "
    f"reject with comments, comments shown to the author, approval details. Meets {A11Y}. Done when: "
    f"AC1, AC2, AC3 and AC5 pass in `apps/web/tests/e2e/knowledge-approval.spec.ts` with axe-core.",
    [1, 2, 3, 5], [":fe"])
s.t("sec", "SEC", "SEC", 3,
    "Review the approval workflow for step-up, separation of duties and audit",
    "Review: step-up window enforced on the server (verifies CTL-10), author cannot approve "
    "(CTL-15), only approved versions are indexed (CTL-52), audit with request ID (CTL-57). Done when: "
    "the review note marks these verified for AC1, AC2 and AC4 with no open high finding.",
    [1, 2, 4], [":be"])
s.qa(6, "Automate E21-S02 acceptance tests for document approval",
     f"{QA_BASE}; {PW_WEB}. Cases: author A submits and approver B approves after step-up within 5 "
     f"minutes, stale step-up refused, author approving own 403 `SEGREGATION_OF_DUTIES`, rejection "
     f"returns to Draft with comments, audit entries with request ID, tenant B 404, keyboard, contrast and axe "
     f"checks in English and Hindi. Done when: AC1-AC5 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S03 supersede everywhere
s = EPIC.story("S03")
s.t("db", "DB", "DB", 3,
    "Deactivate superseded chunks in the same transaction as supersession",
    "Alembic revision: trigger on `knowledge_document_versions` that sets `knowledge_chunks.is_active` "
    "false for a version moving to `superseded`, as defence in depth beside the service; check that "
    "every `knowledge_chunks` partition has RLS T1 with FORCE and the partial scope index "
    "`(tenant_id, audience, locale, branch_id, department_id) WHERE is_active`. Reversible. Done when: "
    "AC1 and AC4 hold in `apps/backend/tests/integration/knowledge/test_supersede_trigger.py` with a "
    "tenant B chunk never visible.",
    [1, 4], ["E21-S01:db"])
s.t("be", "BE", "BE", 6,
    "Supersede old versions on approval, serve a read-only archive and flag overdue reviews",
    f"`{KN}/app/documents.py`: approving v3 marks v2 Superseded in the same transaction, so browse and "
    f"search drop it at once; `GET /api/v1/knowledge/documents/{{document_id}}/archive` serves "
    f"superseded versions read-only with a SUPERSEDED watermark to quality coordinators only (others "
    f"403 `FORBIDDEN`); the daily review job marks documents past their review date Review overdue, "
    f"lists them for the coordinator and keeps them current unless the tenant rule "
    f"`knowledge.withdraw_on_expiry` is on. Audit `document.supersede`. Done when: AC1-AC4 API paths "
    f"pass in `apps/backend/tests/integration/knowledge/test_supersede.py`.",
    [1, 2, 3, 4], ["E21-S02:be", ":db"])
s.t("ai", "AI", "AI", 4,
    "Drop superseded chunks from the retrieval index within 5 minutes, with a query-time filter",
    f"`{KN}/app/ingest.py` handler for `kb.version_published` on the `embeddings` queue (backend LLD "
    f"8.4, 9.11): deletes the superseded version's chunks within 5 minutes and retries on failure "
    f"(maxReceiveCount 5, then DLQ); retrieval always filters `is_active` and version status, so a "
    f"failed job never serves superseded text; metric `kb_index_lag_seconds`. Done when: AC1 and AC4 "
    f"pass in `apps/backend/tests/integration/knowledge/test_index_removal.py` with the job forced to "
    f"fail.",
    [1, 4], [":db", "E10-S04-T02"])
s.t("sec", "SEC", "SEC", 2,
    "Review supersession for retrieval scope and tenant isolation of chunks",
    "Review: superseded and draft text never retrievable (verifies CTL-52), RLS on chunk partitions "
    "(CTL-16), archive access by role (CTL-15). Done when: the review note marks these verified for "
    "AC1, AC2 and AC4.",
    [1, 2, 4], [":ai", ":be"])
s.qa(4, "Automate E21-S03 acceptance tests for archiving superseded versions",
     f"{QA_BASE}. Cases: v3 approval removes v2 from browse, search and retrieval within 5 minutes "
     f"and marks it Superseded, archive read-only and watermarked for coordinators and 403 for "
     f"others, Review overdue with and without the withdraw rule, failed index job still excluded at "
     f"query time, audit `document.supersede`, no cross-tenant chunk. Done when: AC1-AC4 are automated "
     f"and green in CI.",
     [":ai", ":be"])

# ---------------------------------------------------------------- S04 review reminders
s = EPIC.story("S04")
s.t("be", "BE", "BE", 8,
    "Remind owners 30 days, 7 days and on the review date, and record no-change reviews",
    f"`knowledge.review_reminders` job in `{KN}/jobs.py` (daily 07:00 local, backend LLD 8.5): "
    f"in-app and email reminders to the owner at 30 days, 7 days and on the date, once per document "
    f"and threshold, only to the tenant's own staff; email failures retry 3 times while the in-app "
    f"reminder still appears; audit `document.review_reminder` per send. "
    f"`POST /api/v1/knowledge/documents/{{document_id}}/review` with Reviewed, no change followed by "
    f"re-approval keeps the version number, moves the review date by the cycle and writes audit "
    f"`document.review`. `GET /api/v1/knowledge/review-due` lists overdue documents with owner and "
    f"days overdue per branch. Done when: AC1-AC4 pass in "
    f"`apps/backend/tests/integration/knowledge/test_review_reminders.py` with a frozen clock.",
    [1, 2, 3, 4], ["E21-S02:be", "P4-S07", "P2-S09"])
s.t("ui", "FE", "UI", 4,
    "Add the Overdue reviews view and the Reviewed, no change action",
    f"Overdue reviews tab on `apps/web/app/(staff)/knowledge/documents/page.tsx` (owner, days overdue, "
    f"branch) and a Reviewed, no change action on the document page, using the generated "
    f"`packages/api-client` calls. Meets {A11Y}. Done when: AC2 and AC3 pass in "
    f"`apps/web/tests/e2e/knowledge-reviews.spec.ts` with axe-core.",
    [2, 3], [":be", "E21-S01:fe"])
s.qa(4, "Automate E21-S04 acceptance tests for review reminders",
     f"{QA_BASE}; {PW_WEB}. Cases: reminders on 1 Jan, 24 Jan and 31 Jan for a 31 Jan review, no-change "
     f"review keeps the version and moves the date with audit `document.review`, overdue list per "
     f"branch, reminders only to the tenant's staff, email provider failure retried 3 times with the "
     f"in-app reminder shown, audit `document.review_reminder`. Done when: AC1-AC4 are automated and "
     f"green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S05 read and acknowledge
s = EPIC.story("S05")
s.t("db", "DB", "DB", 3,
    "Create `knowledge_assignments` and `knowledge_acknowledgements` with coverage indexes",
    "Alembic revision: `knowledge_assignments` (role, optional branch and department, "
    "`uq_knowledge_assignments_scope`) and `knowledge_acknowledgements` (profile A, T5, "
    "`uq_knowledge_acknowledgements_once` per user and version) as in data LLD 3.9, RLS T1 with "
    "FORCE; index `(tenant_id, document_version_id)` on acknowledgements for coverage queries. Reversible. Done when: AC2 and AC5 storage rules hold in "
    "`apps/backend/tests/integration/knowledge/test_ack_schema.py` (second acknowledgement of the "
    "same version refused, tenant B rows invisible).",
    [2, 5], ["E21-S01:db"])
s.t("be", "BE", "BE", 8,
    "Serve To acknowledge lists, one-tap acknowledgement and coverage",
    f"`{KN}/app/acknowledgements.py`: `GET /api/v1/knowledge/to-acknowledge` from assignments for the "
    f"caller's role, branch and department and the current version; "
    f"`POST /api/v1/knowledge/documents/{{document_id}}/acknowledge` (backend LLD 7.3) accepted only "
    f"after the caller opened that version, recording user, version and time, with audit "
    f"`document.acknowledge`; approval of a new version keeps earlier acknowledgements and requires a "
    f"new one; `GET /api/v1/knowledge/coverage` gives the percentage per department and branch with "
    f"pending staff. Tenant isolation by RLS and service checks. Done when: AC1, AC2, AC3 and AC5 pass "
    f"in `apps/backend/tests/integration/knowledge/test_acknowledgements.py`.",
    [1, 2, 3, 5], [":db", "E21-S02:be"])
s.t("fe", "FE", "FE", 2,
    "Add acknowledgement and coverage hooks",
    "`apps/web/features/knowledge/ack-api.ts`: To acknowledge list, open-then-acknowledge mutation, "
    "coverage query. Done when: AC1 data path is covered by Vitest tests.",
    [1], [":be"])
s.t("ui", "FE", "UI", 8,
    "Build the phone-first To acknowledge list and the coverage view",
    f"`apps/web/app/(staff)/knowledge/acknowledge/page.tsx` (phone-first layout) with document view "
    f"and an I have read and understood button, and `apps/web/app/(staff)/knowledge/coverage/page.tsx` "
    f"for coordinators. Meets {A11Y}. Done when: AC1, AC3 and AC4 pass in "
    f"`apps/web/tests/e2e/knowledge-ack.spec.ts` with a phone viewport and axe-core.",
    [1, 3, 4], [":fe"])
s.qa(6, "Automate E21-S05 acceptance tests for read and acknowledge",
     f"{QA_BASE}; {PW_WEB}. Cases: NUR-SOP-014 v3 listed for branch X nursing and acknowledged after "
     f"opening, v4 approval keeps history and requires a new acknowledgement, coverage per department "
     f"and branch with pending staff, phone viewport keyboard, contrast and axe checks in English and Hindi, audit "
     f"`document.acknowledge`, tenant B never sees tenant A acknowledgements. Done when: AC1-AC5 are "
     f"automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S06 control box and downtime pack
s = EPIC.story("S06")
s.t("be", "BE", "BE", 8,
    "Export documents as PDFs with the NABH control box on every page",
    f"`{KN}/app/exports.py` on the `render` queue: every page carries document code, issue or version "
    f"number, issue date, next revision date, approver, page x of y, Uncontrolled when printed, "
    f"printed by and time; superseded versions exported by a coordinator carry a SUPERSEDED watermark "
    f"on every page. DOCX sources need a PDF conversion step; the converter is a new dependency to "
    f"approve (Not verified which one runs on Python 3.14 in the heavy worker). Audit "
    f"`document.export` with user, version and time; another tenant's document returns 404. Done "
    f"when: AC1, AC2 and AC4 pass in `apps/backend/tests/integration/knowledge/test_control_box.py`, "
    f"which reads the rendered PDF text of every page.",
    [1, 2, 4], ["E21-S02:be"])
s.t("pack", "BE", "BE", 4,
    "Build the nightly downtime pack per branch for branch admins and quality roles",
    f"`knowledge.downtime_pack` job in `{KN}/jobs.py` (02:00 local, backend LLD 8.5): current approved "
    f"documents of each branch rendered with the control box into one pack in `S3_EXPORTS_BUCKET` "
    f"under the tenant prefix; `GET /api/v1/knowledge/downtime-packs/{{branch_id}}/latest` returns a "
    f"short-lived download only to branch admins and quality roles (others 403); each download writes "
    f"audit `document.export`. Done when: AC3 and AC4 pass in "
    f"`apps/backend/tests/integration/knowledge/test_downtime_pack.py`.",
    [3, 4], [":be"])
s.t("ops", "OPS", "OPS", 3,
    "Provision downtime-pack storage rules and a job-failure alarm",
    "Terraform in `infrastructure/terraform/modules/storage/` for the downtime-pack prefix of the "
    "exports bucket (SSE-KMS, ap-south-1, lifecycle keeping the last 7 packs) and a CloudWatch alarm "
    "when `knowledge.downtime_pack` fails for a tenant. Done when: AC3 storage and alerting are in "
    "`terraform plan` with no drift and the alarm fires in staging on a forced failure.",
    [3], [":pack", "P1-S05"])
s.t("sec", "SEC", "SEC", 2,
    "Review document exports and downtime packs for access control",
    "Review: role checks on exports and packs (verifies CTL-15), presigned download lifetime and "
    "tenant prefix (CTL-56, CTL-18), export audit (CTL-57). Done when: the review note marks these "
    "verified for AC3 and AC4.",
    [3, 4], [":pack"])
s.t("doc", "DOC", "OPS", 2,
    "Write the downtime pack runbook for hospital IT outages",
    "Runbook entry in `docs/operations/runbook.md` and a tenant-facing note: where the nightly pack is, "
    "who may download it, how to use it during an outage (NABH IMS.1.e) and what to do if the job "
    "failed. Done when: AC3 operating steps are documented.",
    [3], [":ops"])
s.qa(4, "Automate E21-S06 acceptance tests for exports and downtime packs",
     f"{QA_BASE}. Cases: control box fields on every page, SUPERSEDED watermark on every page of a "
     f"superseded export, 02:00 pack per branch downloadable only by branch admins and quality roles, "
     f"audit `document.export`, tenant B 404. Done when: AC1-AC4 are automated and green in CI.",
     [":pack", ":be"])

# ---------------------------------------------------------------- S07 staff assistant
s = EPIC.story("S07")
s.t("ret", "AI", "AI", 8,
    "Implement scoped hybrid retrieval over current approved staff documents",
    f"`{KN}/app/retrieval.py` with the backend LLD 9.11 query: HNSW on `embedding halfvec(768)` and "
    f"Postgres FTS fused with reciprocal-rank fusion (k = 50), filters `is_active`, audience staff or "
    f"both, locale, `branch_id` and `department_id` from the caller's scope, explicit `tenant_id` "
    f"plus RLS, `SET LOCAL` iterative index scan, all values bound; reranker as a self-hosted "
    f"cross-encoder when available, otherwise RRF top 5 with a cosine floor; the tenant grounding "
    f"threshold decides refusal. Done when: AC1 and AC3 retrieval rules pass in "
    f"`apps/backend/tests/integration/knowledge/test_staff_retrieval.py`.",
    [1, 3], ["E21-S03:ai", "E10-S04-T03"])
s.t("ans", "AI", "AI", 12,
    "Generate quoted answers with code-rendered citations, or refuse",
    "Prompt `apps/backend/src/clinic/assistant/prompts/staff_answer/v1.md` (flash-lite, 8 s, backend "
    "LLD 9.10) with structured output {answer, citations[{chunk_id, quote}]}; the output guard checks "
    "every cited chunk was retrieved in this run and is active, every quote appears in its chunk and "
    "every number appears in a quote; citations rendered by code (FIN-SOP-007 v3 §4.2). Below the "
    "threshold or on any failed check the answer is the refusal I cannot find this in current approved "
    "documents with Ask the document owner, and the redacted question is counted in `knowledge_gaps`. "
    "Document text is passed as delimited quoted data. Presidio runs before the model and the trace; "
    "question, cited chunks and model version are recorded for audit. Done when: AC1, AC3, AC4 and "
    "AC6 pass in `apps/backend/tests/integration/assistant/test_staff_answer.py`.",
    [1, 3, 4, 6], [":ret", "P6-S03", "P6-S05"])
s.t("eval", "AI", "AI", 8,
    "Add the staff knowledge evaluation suite to the CI gate",
    "Cases in the Knowledge and Injection suites (backend LLD 9.12) under `apps/backend/tests/evals/`: "
    "conflicting v2 and v3 instructions must cite v3 only and any draft or superseded citation fails, "
    "document-borne instructions such as ignore previous instructions, unanswerable questions, and an "
    "isolation eval proving a tenant A user never retrieves a tenant B chunk; two runs per scenario. "
    "Done when: AC2, AC4 and AC7 (isolation) pass in the CI evaluation job.",
    [2, 4, 7], [":ans", "P6-S06"])
s.t("be", "BE", "BE", 6,
    "Serve the staff question endpoint with the 8-second fallback to document links",
    f"`POST /api/v1/knowledge/ask` (backend LLD 7.3, streamed as SSE, rate-limit class AI, entitlement "
    f"F21) in `{KN}/api/staff.py`: if the answer is not ready in 8 s, returns the top 5 current "
    f"documents as links without a generated answer; writes audit `knowledge.ask` with the question "
    f"redacted, cited chunk IDs and model version. Done when: AC5 and AC6 pass in "
    f"`apps/backend/tests/integration/knowledge/test_ask_endpoint.py` with a slow fake model.",
    [5, 6], [":ans"])
s.t("fe", "FE", "FE", 3,
    "Add the streaming ask client with the timeout fallback",
    "`apps/web/features/knowledge/ask-api.ts`: fetch-based SSE reader, abort on navigation, render "
    "fallback links when the stream ends without an answer. Done when: AC5 and AC7 data paths are "
    "covered by Vitest tests.",
    [5, 7], [":be"])
s.t("ui", "FE", "UI", 8,
    "Build the staff assistant panel with quoted passages and citation links",
    f"`apps/web/app/(staff)/knowledge/page.tsx`: question box, answer quoting the passage, citations "
    f"as links to the cited version and section, refusal with Ask the document owner, fallback list "
    f"of documents. Meets {A11Y}. Done when: AC1, AC3, AC5 and AC7 pass in "
    f"`apps/web/tests/e2e/knowledge-assistant.spec.ts` with axe-core.",
    [1, 3, 5, 7], [":fe"])
s.t("sec", "SEC", "SEC", 4,
    "Security review of the staff assistant against OWASP LLM 2025",
    "Review against LLM01 (prompt injection), LLM08 (vector and embedding weaknesses) and LLM09 "
    "(misinformation): quoted-data handling, output guard, retrieval scope and RLS on chunks, India "
    "processing of embeddings and the model; verifies CTL-46, CTL-47, CTL-52, CTL-53 and CTL-16. Done "
    "when: the review note marks these verified for AC1, AC3, AC4, AC6 and AC7 with no open high "
    "finding.",
    [1, 3, 4, 6, 7], [":ans", ":be"])
s.qa(8, "Automate E21-S07 acceptance tests for the staff assistant",
     f"{QA_BASE}; {PW_WEB}; evaluation suites run twice per scenario. Cases: refund question cites "
     f"FIN-SOP-007 v3 section 4.2 from scope-filtered current chunks, v2/v3 conflict cites v3 only, "
     f"below-threshold and failed-check refusals, injection text treated as data, 8 s timeout returns "
     f"top 5 links, redaction before model and trace with audit fields, citation links, tenant "
     f"isolation eval, keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC7 are automated and green "
     f"in CI.",
     [":ui", ":eval"])

# ---------------------------------------------------------------- S08 route to owner
s = EPIC.story("S08")
s.t("db", "DB", "DB", 3,
    "Create `knowledge_questions` for routed questions and their response timer",
    "Alembic revision: `knowledge_questions` as in data LLD 3.9 (`knowledge_gap_id`, `asked_by`, "
    "`question_redacted`, `matched_document_id`, `routed_to`, `respond_by`, `status` open, answered, "
    "escalated or closed, `escalated_at`, `answer_redacted`, `faq_version_id`; profile M, RLS T1 with "
    "FORCE) and job kind `knowledge_question_response` added to the `scheduled_jobs` CHECK list. "
    "Reversible. Done when: AC1 and AC3 storage holds in "
    "`apps/backend/tests/integration/knowledge/test_questions_schema.py` with the tenant B insert "
    "refused.",
    [1, 3], ["E21-S01:db"])
s.t("be", "BE", "BE", 8,
    "Route unanswered questions to document owners and keep their answers behind approval",
    f"`{KN}/app/questions.py`: `POST /api/v1/knowledge/questions` from a refusal routes to the owner "
    f"of the closest-matching document or, if none, to the quality coordinator, with the tenant "
    f"response target (`knowledge.owner_answer_target_days`, default 2 working days) as a "
    f"`scheduled_jobs` timer; `GET /api/v1/knowledge/questions?assigned=me` is the owner inbox; "
    f"answering notifies the asker and creates an FAQ draft version that the assistant cannot use "
    f"until approved through E21-S02; the timer escalates to the quality coordinator. Only the "
    f"tenant's own owners receive its questions. Audit `knowledge.question_route` and "
    f"`knowledge.owner_answer`. Done when: AC1-AC4 API paths pass in "
    f"`apps/backend/tests/integration/knowledge/test_questions.py`.",
    [1, 2, 3, 4], [":db", "E21-S07:ans", "P4-S08", "P4-S08-T03", "P4-S08-T06"])
s.t("fe", "FE", "FE", 2,
    "Add question routing and owner inbox hooks",
    "`apps/web/features/knowledge/questions-api.ts`: ask-owner mutation, inbox query, answer "
    "mutation. Done when: AC1 and AC2 data paths are covered by Vitest tests.",
    [1, 2], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the Ask the document owner action and the owner inbox",
    f"Ask the document owner on the assistant refusal and "
    f"`apps/web/app/(staff)/knowledge/questions/page.tsx` for owners with due time as text. Meets "
    f"{A11Y}. Done when: AC1, AC2 and AC4 pass in `apps/web/tests/e2e/knowledge-questions.spec.ts` "
    f"with axe-core.",
    [1, 2, 4], [":fe"])
s.qa(4, "Automate E21-S08 acceptance tests for routing questions to owners",
     f"{QA_BASE}; {PW_WEB}. Cases: refusal routed to the closest document's owner or the coordinator "
     f"with a 2-working-day target, answer notifies the asker and stays unusable until approved, "
     f"escalation when the target passes, audits, only the tenant's own owners, keyboard, contrast and axe "
     f"checks in English and Hindi. Done when: AC1-AC4 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S09 tenant eval gates
s = EPIC.story("S09")
s.t("cand", "AI", "AI", 8,
    "Turn staff ratings and corrections into Presidio-checked candidate eval cases per tenant",
    "`POST /api/v1/knowledge/answers/{answer_id}/feedback` (backend LLD 7.3) stores "
    "`answer_feedback` and a Langfuse score with the reason and corrected citation; the "
    "`evals.candidates` nightly job (8.5), extending the candidate pipeline of E10-S10-T03 and "
    "P6-S06-T04 to the staff knowledge suite, creates a draft `eval_cases` row (suite knowledge_answers) "
    "for that tenant only, after a Presidio check that rejects any case with a patient identifier; "
    "`POST /api/v1/assistant/eval-cases/{case_id}/promote` by the quality coordinator approves it with "
    "audit `eval.case_promote`. Done when: AC1, AC3 and AC4 (audit) pass in "
    "`apps/backend/tests/integration/assistant/test_eval_candidates.py`.",
    [1, 3, 4], ["E21-S07:ans", "P6-S04", "E10-S10-T03", "P6-S06-T04"])
s.t("runner", "AI", "AI", 6,
    "Score tenant evaluation sets for faithfulness and citation accuracy",
    "`apps/backend/src/clinic/assistant/evals/tenant_runner.py`: runs each tenant's approved "
    "knowledge cases twice, computes faithfulness and citation accuracy with deterministic quote "
    "checks, compares with the tenant thresholds and records results per prompt and model version "
    "for the rollout gate (`prompt_rollouts`). Done when: AC2 and AC3 pass in "
    "`apps/backend/tests/unit/assistant/test_tenant_runner.py`.",
    [2, 3], [":cand"])
s.t("ops", "OPS", "OPS", 8,
    "Gate prompt and model changes on tenant evaluation sets in CI, failing closed",
    "`tenant-evals` job in `.github/workflows/ci.yml` on changes to prompts, model routing, tools or "
    "graph files: reaches Vertex AI through workload identity federation trusting GitHub OIDC in a "
    "separate evaluation project (Not verified: the provider configuration), blocks the merge when "
    "faithfulness or citation accuracy falls below any tenant threshold, fails closed with the "
    "infrastructure error when Vertex is unreachable; the ops rollout API refuses a version without a "
    "passing gate and rolls out tenant by tenant. Done when: AC2 and AC4 are shown by a forced "
    "threshold failure and a forced Vertex outage on a test branch.",
    [2, 4], [":runner", "P6-S06-T01"])
s.t("sec", "SEC", "SEC", 2,
    "Review eval cases for personal data and gate integrity",
    "Review: eval cases carry no patient identifiers and belong to one tenant (verifies CTL-46), gate "
    "cannot be bypassed and fails closed (CTL-51), Langfuse scores masked (CTL-54). Done when: the "
    "review note marks these verified for AC2-AC4.",
    [2, 3, 4], [":ops"])
s.t("doc", "DOC", "OPS", 1,
    "Write the runbook for a failed or unavailable tenant evaluation gate",
    "Runbook entry in `docs/operations/runbook.md`: reading the gate report, what eval unavailable "
    "means, and that the gate is never skipped. Done when: AC4 operating steps are documented.",
    [4], [":ops"])
s.qa(4, "Automate E21-S09 acceptance tests for tenant evaluation gates",
     f"{QA_BASE}. Cases: a down-rating with a corrected citation becomes a pending candidate for that "
     f"tenant only, a below-threshold change is blocked and a passing one rolls out tenant by tenant, "
     f"a case with a patient identifier is rejected, Vertex unreachable fails the gate closed, audit "
     f"`eval.case_promote`. Done when: AC1-AC4 are automated and green in CI.",
     [":ops"])

# ---------------------------------------------------------------- S10 settings
s = EPIC.story("S10")
s.t("db", "DB", "DB", 2,
    "Constrain knowledge review cycles to 1-36 months",
    "Alembic revision: CHECK on `knowledge_documents.review_cycle_months` BETWEEN 1 AND 36 added NOT "
    "VALID then validated (the constraint E21-S01 relies on, if not yet present). Reversible. Done "
    "when: AC1 limits hold in `apps/backend/tests/integration/knowledge/test_settings_schema.py`.",
    [1], ["E21-S01:db"])
s.t("be", "BE", "BE", 6,
    "Serve knowledge hub settings with validation, plan gate and audit",
    f"`{KN}/app/settings.py` with `GET`/`PUT /api/v1/knowledge/settings` (QA, CA; If-Match): approvers "
    f"per department, `knowledge.default_review_cycle_months` (6, 12 or 24 offered, default 12; outside "
    f"1-36 returns 422), "
    f"acknowledgement assignments, access scopes, `knowledge.withdraw_on_expiry` and "
    f"`knowledge.owner_answer_target_days` in `clinic_settings.settings_doc`; new documents use them. "
    f"`Entitlements.require('F21')` returns 403 `FEATURE_NOT_IN_PLAN` for Clinic plans. Audit "
    f"`knowledge.settings_update` with before and after; a write for another tenant's scope returns "
    f"404. Done when: AC1-AC3 API paths pass in "
    f"`apps/backend/tests/integration/knowledge/test_knowledge_settings.py`.",
    [1, 2, 3], [":db", "P2-S06", "P2-S07"])
s.t("fe", "FE", "FE", 2,
    "Add knowledge settings hooks",
    "`apps/web/features/knowledge/settings-api.ts`: query and PUT with If-Match and field errors; "
    "FEATURE_NOT_IN_PLAN hides the section. Done when: AC1 and AC2 data paths are covered by Vitest "
    "tests.",
    [1, 2], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the knowledge hub settings page",
    f"`apps/web/app/(staff)/settings/knowledge/page.tsx`: approvers per department, review cycles, "
    f"assignments, scopes, withdraw rule, owner response target; hidden for Clinic plans. Meets "
    f"{A11Y}. Done when: AC1-AC3 pass in `apps/web/tests/e2e/knowledge-settings.spec.ts` with axe-core.",
    [1, 2, 3], [":fe"])
s.t("doc", "DOC", "BE", 1,
    "Document the knowledge hub tenant settings",
    "Add the knowledge keys, limits and defaults to `docs/operations/tenant-settings.md` and the "
    "endpoints to `docs/api/staff-api.md`. Done when: AC1 limits are documented.",
    [1], [":be"])
s.qa(4, "Automate E21-S10 acceptance tests for knowledge settings",
     f"{QA_BASE}; {PW_WEB}. Cases: approvers per department and 6, 12 or 24 month cycles applied to "
     f"new documents, 0 and 37 months return 422, Clinic plan hidden and 403, audit "
     f"`knowledge.settings_update`, tenant B scope 404, keyboard, contrast and axe checks in English and Hindi. Done when: "
     f"AC1-AC3 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S11 metering
s = EPIC.story("S11")
s.t("db", "DB", "DB", 2,
    "Prove the ledger refuses changes for staff-answer and knowledge-storage cost",
    "No new meters: staff answers are counted on `meter.ai_token` with `attributes.purpose = "
    "'staff_answer'` and knowledge-hub storage on `meter.document_storage_mb` (data LLD meter "
    "catalogue; the criteria's ai.staff_answer and documents.storage_mb). This task adds the test that "
    "`clinic_app` cannot UPDATE or DELETE `usage_events` and checks both feature codes exist in "
    "`features`. Done when: AC4 append-only behaviour passes in "
    "`apps/backend/tests/integration/platform/test_knowledge_meters.py`.",
    [1, 2, 4], ["E05-S07"])
s.t("be", "BE", "BE", 6,
    "Meter staff answers and knowledge-hub storage per tenant",
    "Metering consumer writes one `meter.ai_token` event with `attributes.purpose = 'staff_answer'` "
    "per answer from its `ai_usage` row (tenant, model, input and output tokens, cost in paise; "
    "idempotency key = `ai_usage` ID); the nightly `documents.storage_meter` job (backend LLD 8.5) "
    "records `meter.document_storage_mb` for knowledge-hub files per tenant from object sizes under the "
    "tenant prefix; the operations cost view (`GET /api/ops/v1/ai/costs` and `GET /api/ops/v1/usage`, "
    "backend LLD 7.5) shows answer counts, token cost and storage read from `usage_events` directly "
    "(not the hourly `usage_rollups`), within 15 minutes of the last event; tenant users see only "
    "their own events. Done when: AC1-AC4 pass in "
    "`apps/backend/tests/integration/knowledge/test_knowledge_metering.py`.",
    [1, 2, 3, 4], [":db", "E21-S07:be", "E05-S07-T02"])
s.t("sec", "SEC", "SEC", 2,
    "Review knowledge metering for idempotency and ledger integrity",
    "Review: idempotent usage writes (verifies CTL-24), append-only ledger and tenant-scoped reads "
    "(CTL-16). Done when: the review note marks these verified for AC1 and AC4.",
    [1, 4], [":be"])
s.qa(3, "Automate E21-S11 acceptance tests for knowledge metering",
     f"{QA_BASE}. Cases: one `meter.ai_token` event with purpose `staff_answer` per answer with "
     f"tokens and paise, nightly `meter.document_storage_mb` figure per tenant, the ops cost view "
     f"within 15 minutes read from the ledger, UPDATE and DELETE refused, tenant B "
     f"sees none of tenant A's events. Done when: AC1-AC4 are automated and green in CI.",
     [":be"])
