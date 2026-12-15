"""E04 integration hub, stories S01-S06."""

from common import A11Y, A11Y_TEST, AUDIT, BEE, DBE, FEE, INTE, OPSE, PG, UI, XT, T, story

S01 = story(
    "E04-S01",
    T(
        "DB",
        "Write revision 0026 integration tables with FORCE RLS and pinned adapter versions",
        "Create `apps/backend/migrations/versions/0026_integration.py` (data LLD 3.14 and 4.6, R2): `connectors`, "
        "`connector_credentials`, `connector_mappings`, `sync_runs`, `outbound_webhook_subscriptions` and "
        "`outbound_webhook_deliveries` born final with `tenant_id`, FORCE RLS and the T1 policy, indexes leading with "
        "`tenant_id`; `platform.connector_types` (T3, no patient data) in platform revision p004. Include "
        "`connectors.adapter_version` and `mapping_version` (a tenant stays on its pinned version, E04-S05-AC3) and "
        "`uq_connector_types_code_adapter_version` on (`code`, `adapter_version`), as data LLD 3.14 now specifies. Downgrade "
        "drops while empty. "
        "Done when: E04-S01-AC1, AC3 and AC5 (RLS) hold in `test_migrations.py::test_0026_integration`.",
        6,
        [1, 3, 5],
        ["P2-S04-T05", "E01-S01-T01"],
    ),
    T(
        "BE",
        "Create, list and activate connectors from the catalogue within the plan limit",
        "Add `apps/backend/src/clinic/integration/app/connectors.py` and `integration/api/staff.py`: `GET /api/v1/"
        "connectors`, `POST /api/v1/connectors` (step-up, 401 `STEP_UP_REQUIRED` per P3-S09, `Idempotency-Key`; type, adapter version, environment, "
        "branch scope; status `draft`), `GET` and `PATCH /api/v1/connectors/{connector_id}` (If-Match), and "
        "`POST /api/v1/connectors/{connector_id}/test`, which runs the adapter's `test_connection` and records the "
        "outcome (E04-S10 adds round-trip time and HIS version to the screen; E04-S12 adds the mapping gate). "
        "Activation moves `draft` to `active` only after a passing test connection, else `CONNECTOR_NOT_TESTED`. The "
        "count of active connectors is checked with `platform.contracts.Entitlements.limit` (F4 one, F4.hub many): a "
        "second activation on Hospital returns 409 `PLAN_LIMIT_REACHED` with reason `connectors`, naming the Hospital "
        "chain plan, while drafts can still be saved. Audit action `integration.connector.changed`. " + XT + " "
        "Done when: E04-S01-AC1, AC2, AC3 and AC5 pass `apps/backend/tests/integration/test_connectors.py`.",
        8,
        [1, 2, 3, 5],
        ["T01", "P2-S07-T02", "P3-S09-T01", "P2-S10-T02"],
    ),
    T(
        "BE",
        "Disable a connector: stop schedules within a minute, drain in-flight jobs, fall back for booking",
        "Add `POST /api/v1/connectors/{connector_id}/disable` (state transition, confirmation required) beside the "
        "LLD's pause and resume: status `disabled`; `connector.pull` skips it from the next tick (at most 1 minute); "
        "in-flight `connector-sync` messages finish or go to `dead_letters`; the booking service reads the tenant's "
        "fallback mode (E04-S04) through `integration.contracts.Connectors.master_of`. Audit action "
        "`integration.connector.disabled`. " + AUDIT + " "
        "Done when: E04-S01-AC4 passes `test_connectors.py::test_disable`.",
        6,
        [4],
        ["T02", "P4-S03-T02"],
    ),
    T(
        "INT",
        "Resolve adapters from the catalogue so tenants share code and keep their own config",
        "Add `apps/backend/src/clinic/integration/infra/adapters/registry.py` mapping (`code`, `adapter_version`) to an "
        "adapter class; each tenant instance supplies its own mappings, credentials and schedule; `connector.pull` "
        "reads the per-connector schedule and status on every tick. "
        "Done when: E04-S01-AC3 (two tenants on one adapter version with separate config) and AC4 (no pull after "
        "disable) pass adapter registry tests.",
        4,
        [3, 4],
        ["T02"],
    ),
    T(
        "FE",
        "Wire connector list, detail, create and disable calls",
        "Add `apps/web/features/integrations/api.ts` (generated client, query keys, `Idempotency-Key`, If-Match, "
        "the `STEP_UP_REQUIRED` step-up flow, `PLAN_LIMIT_REACHED` (reason `connectors`) and `CONNECTOR_NOT_TESTED` mapping). "
        "Done when: Vitest covers the E04-S01-AC2 mapping.",
        3,
        [1, 2],
        ["T02", "T03"],
        FEE,
    ),
    T(
        "FE",
        "Build the connector list and detail pages under `/settings/integrations`",
        "Build `apps/web/app/(staff)/settings/integrations/page.tsx` and `[connectorId]/page.tsx`: add from the "
        "catalogue (type, version, environment, branch), status as text and icon, enable and disable with "
        f"confirmation, the plan-limit message; {A11Y}. "
        "Done when: E04-S01-AC1, AC2, AC4 and AC6 are met on desktop and tablet projects.",
        8,
        [1, 2, 4, 6],
        ["T05"],
        UI,
    ),
    T(
        "SEC",
        "Review connector management for isolation, entitlements and step-up",
        "Review tenant isolation on every connector route, the step-up on create, entitlement enforcement in the "
        "service layer, and audit content. Verifies CTL-03, CTL-15 and CTL-16. "
        "Done when: E04-S01-AC2 and AC5 are confirmed with no open high finding.",
        3,
        [2, 5],
        ["T02", "T03"],
    ),
    T(
        "DOC",
        "Document the connector endpoints",
        "Add the connector endpoints (create, activate rule, disable, plan limit) to `docs/api/staff-api.md`. "
        "Done when: the guide matches E04-S01-AC1, AC2 and AC4.",
        1,
        [1, 2, 4],
        ["T03"],
        BEE,
    ),
    T(
        "QA",
        "Automate connector management criteria",
        f"Integration tests ({PG}): draft then active after a passing test (AC1); plan limit gives 409 `PLAN_LIMIT_REACHED` and drafts still save (AC2); two tenants on one "
        "adapter version (AC3); disable stops pulls within 1 minute and drains in-flight work (AC4); cross-tenant case "
        "in the isolation suite (AC5). Playwright `apps/web/tests/e2e/connectors.spec.ts` with "
        f"{A11Y_TEST} (AC6). "
        "Done when: E04-S01-AC1 to AC6 pass.",
        8,
        [1, 2, 3, 4, 5, 6],
        ["T04", "T06"],
    ),
)

S02 = story(
    "E04-S02",
    T(
        "DB",
        "Add credential test evidence to `connector_credentials`",
        "In revision 0026 (or the next free one) add `connector_credentials.tested_at` (data LLD 3.14) and confirm `status` "
        "(`active`, `previous`, `retired`), `retire_after` and `enc_key_version`; no plaintext column exists. "
        "Done when: E04-S02-AC1 and AC2 states are storable, covered by `test_migrations.py`.",
        2,
        [1, 2],
        ["E04-S01-T01"],
    ),
    T(
        "BE",
        "Store, test, rotate and destroy connector secrets without ever returning them",
        "Serve `PUT /api/v1/connectors/{connector_id}/credentials` (write-only, step-up, scope `integration.manage`) "
        "in `apps/backend/src/clinic/integration/app/credentials.py`: test the new secret through the adapter's "
        "`test_connection` first; encrypt with the tenant data key and KMS encryption context purpose "
        "`connector_secret` (BE-33); respond with the last 4 characters and the update time only; keep the previous "
        "version for 24 hours (`retire_after`), then `connector_credentials.retire` destroys it. Workers decrypt in "
        "memory for one call and emit `connector_credential_decrypts` per tenant to CloudWatch. A caller without "
        "`integration.manage` gets 403 `FORBIDDEN`, audited. Audit action `integration.credential.rotated` (create, "
        "rotate, test, delete) with key version only. " + AUDIT + " No secret in logs, traces or problem bodies. "
        "Done when: E04-S02-AC1 to AC5 pass `apps/backend/tests/integration/test_connector_credentials.py`.",
        8,
        [1, 2, 3, 4, 5],
        ["T01", "E04-S01-T02"],
    ),
    T(
        "OPS",
        "Restrict connector-secret decryption to the task roles that need it",
        "In `infrastructure/terraform/modules/kms-tenant/` add key-policy statements with encryption-context conditions "
        "so only the worker and api task roles can decrypt purpose `connector_secret` (BE-33), and add the CloudWatch "
        "metric filter and dashboard widget for decrypt counts per tenant. "
        "Done when: E04-S02-AC3 holds: an IAM policy simulation denies other roles and the metric shows per-tenant "
        "counts in staging.",
        4,
        [3],
        ["P1-S07-T01"],
        OPSE,
    ),
    T(
        "FE",
        "Wire the write-only credential call",
        "Add the credential mutation to `apps/web/features/integrations/api.ts` with the `STEP_UP_REQUIRED` step-up flow and 403 mapping; "
        "the value is never kept in client state after submit. "
        "Done when: Vitest covers the E04-S02-AC4 mapping.",
        2,
        [1, 4],
        ["T02"],
        FEE,
    ),
    T(
        "FE",
        "Build the credential form that shows only the last 4 characters and the update time",
        "Add `apps/web/features/integrations/credentials-form.tsx`: write-only fields, rotation flow showing the test "
        "result, `Connected, last updated ...` with the last 4 characters; never displays the saved value; "
        f"{A11Y}. "
        "Done when: E04-S02-AC1 and AC2 are met in the connector detail page.",
        4,
        [1, 2],
        ["T04"],
        UI,
    ),
    T(
        "SEC",
        "Review credential storage, rotation and decryption",
        "Review envelope encryption and encryption context, write-only API, the 24-hour grace and destruction, decrypt "
        "scope by role, and a log and trace scan for secret values. Verifies CTL-32, CTL-39, CTL-40 and CTL-41. "
        "Done when: E04-S02-AC1, AC2, AC3 and AC5 are confirmed with no open high finding.",
        4,
        [1, 2, 3, 5],
        ["T02", "T03"],
    ),
    T(
        "DOC",
        "Document the credential endpoint and rotation",
        "Add the credential endpoint, the rotation grace period and the 403 rule to `docs/api/staff-api.md`, and the "
        "rotation steps to `docs/operations/runbook.md`. "
        "Done when: the documents match E04-S02-AC1, AC2 and AC4.",
        1,
        [1, 2, 4],
        ["T02"],
        BEE,
    ),
    T(
        "QA",
        "Automate credential vault criteria",
        f"Integration tests ({PG}) with a fake KMS at the crypto port: ciphertext only and last-4 responses, and a log "
        "capture with no secret (AC1); rotation tests first, grace 24 hours with a frozen clock, then destroyed (AC2); "
        "decrypt counted per tenant (AC3); 403 without scope, audited (AC4); audit content (AC5). Playwright for the "
        "form. "
        "Done when: E04-S02-AC1 to AC5 pass.",
        6,
        [1, 2, 3, 4, 5],
        ["T02", "T05"],
    ),
)

S03 = story(
    "E04-S03",
    T(
        "DB",
        "Keep HIS ids and content hashes in `connector_mappings` and `his_slots`",
        "Per RENAMES.md and data LLD 3.14, HIS resource ids of synced doctors, departments and schedules live in "
        "`connector_mappings` (`entity` doctor, department or schedule, `external_code` = HIS id, `internal_id`, "
        "`content_hash`, `last_synced_at`) and slots in `his_slots` (`his_slot_ref`, `his_content_hash`); no column is "
        "added to `doctors`, `doctor_departments` or `doctor_schedules`. Confirm both tables in revisions 0026 and 0017 "
        "and add an index on `connector_mappings` (`tenant_id`, `connector_id`, `entity`, `internal_id`) for reverse "
        "lookups. Reversible. "
        "Done when: E04-S03-AC1 upsert keys exist, covered by `test_migrations.py`.",
        3,
        [1],
        ["E04-S01-T01"],
    ),
    T(
        "OPS",
        "Run the HL7 FHIR Validator with the NRCeS IG v6.5.0 package as a private service",
        "Build and scan an image of the HL7 FHIR Validator loaded with the NRCeS IG v6.5.0 package (decision BE-28), "
        "deploy it as a private ECS service reachable only from the worker group, and expose its URL as "
        "`FHIR_VALIDATOR_URL`. Terraform in `infrastructure/terraform/modules/fhir-validator/`. Validator throughput is "
        "Not verified: measure in the first sync spike. "
        "Done when: E04-S03-AC1 and AC2 validations run in staging against the service.",
        6,
        [1, 2],
        ["P1-S03-T03", "P7-S01-T02"],
        OPSE,
    ),
    T(
        "INT",
        "Build the generic FHIR R4 adapter with NRCeS validation and the HIS sync call policy",
        "Implement `apps/backend/src/clinic/integration/infra/adapters/fhir_r4.py` (`HisConnector`, LLD 10.8): "
        "Practitioner, PractitionerRole and Organization validated against NRCeS profiles, Schedule and Slot against "
        "base R4, Pydantic models for the resources used; vendor auth from the adapter checklist; `CallPolicy` "
        "`his.sync` with up to 5 retries, full jitter and `Retry-After`; 429 and 5xx raise `ConnectorRetryable`, "
        "after the last retry the run is `failed`, a `dead_letters` row is written and `connector.sync_failed` alerts "
        "the tenant admin. "
        "Done when: E04-S03-AC1, AC2 and AC3 pass adapter tests against a fake FHIR server with NRCeS example "
        "resources.",
        12,
        [1, 2, 3],
        ["T02", "E04-S02-T02", "P4-S05-T02"],
    ),
    T(
        "BE",
        "Orchestrate scheduled and pushed syncs with content-hash upserts and counts-only logs",
        "Add `apps/backend/src/clinic/integration/app/sync.py`: `connector.pull` (default every 5 minutes) sends work "
        "to the `connector-sync` FIFO queue; upserts into the org and scheduling tables through their contracts, keyed "
        "by the HIS id in `connector_mappings.external_code` (slots by `his_slots.his_slot_ref`) and skipped when "
        "`content_hash` (`his_content_hash` for slots) is unchanged; an invalid resource is skipped with its `OperationOutcome` in the run's S3 "
        "errors object and the failed count on `sync_runs`; FHIR subscription notifications on "
        "`/v1/his/{connector_id}` trigger a sync of that resource. Each run records tenant, connector, read, created, "
        "updated, skipped and failed counts and duration; logs carry no patient name, phone or clinical text. "
        "Done when: E04-S03-AC1, AC2, AC4 (5 minutes polling, 1 minute push) and AC6 pass "
        "`apps/backend/tests/integration/test_fhir_sync.py`.",
        8,
        [1, 2, 4, 6],
        ["T01", "T03", "E01-S04-T02"],
    ),
    T(
        "BE",
        "Find patients by UHID through the connector and link them under E07 rules",
        "Bind the `HisPatientLookup` port (E07-S04) to `find_patient(uhid=...)` for connectors that hold the PATIENTS "
        "capability: exact UHID identifier match only; link through `patients.contracts.Identifiers.add` (kind `uhid`, "
        "`verified_via` `his_match`); differing demographics open a `merge_candidates` review item and are never "
        "overwritten. "
        "Done when: E04-S03-AC5 passes `test_fhir_sync.py::test_uhid_lookup`.",
        6,
        [5],
        ["T03", "E07-S04-T02", "E07-S03-T02"],
    ),
    T(
        "SEC",
        "Review FHIR sync for data minimisation and log hygiene",
        "Review that sync logs, run rows and error objects carry no patient name, phone or clinical text, that patient "
        "data from the HIS is linked only by exact UHID, and that the validator service is private. Verifies CTL-33, "
        "CTL-42 and CTL-58. "
        "Done when: E04-S03-AC5 and AC6 are confirmed with no open high finding.",
        3,
        [5, 6],
        ["T04", "T05"],
    ),
    T(
        "DOC",
        "Document FHIR sync configuration and failure handling",
        "Add `FHIR_VALIDATOR_URL` to `apps/backend/.env.example` and a runbook section on failed syncs, dead letters "
        "and validation failures in `docs/operations/runbook.md`. "
        "Done when: the documents cover E04-S03-AC2 and AC3.",
        1,
        [2, 3],
        ["T04"],
        INTE,
    ),
    T(
        "QA",
        "Automate FHIR sync criteria with a fake FHIR server",
        f"Integration tests ({PG}) against a fake FHIR server at the adapter boundary: profile validation and "
        "unchanged rows not rewritten (AC1); one invalid resource skipped with its OperationOutcome (AC2); 429 with "
        "`Retry-After` and 5xx retried 5 times then failed with a dead letter and alert (AC3); a slot change visible "
        "within 5 minutes by polling and 1 minute by subscription with a frozen clock (AC4); UHID exact match and no "
        "demographic overwrite (AC5); log capture with counts and no personal data (AC6). "
        "Done when: E04-S03-AC1 to AC6 pass.",
        8,
        [1, 2, 3, 4, 5, 6],
        ["T04", "T05"],
    ),
)

S04 = story(
    "E04-S04",
    T(
        "DB",
        "Make sure the double-booking guard covers `pending_his` and HIS holds are keyed for idempotency",
        "Check revision 0018: `ux_appointments_slot_active` and `ex_appointments_no_overlap` must include every "
        "slot-occupying status (`pending_payment`, `pending_his`, `booked`, `booked_pay_at_counter`; KNOWN-CONFLICTS "
        "item 5). If 0018 shipped without `pending_his`, add a revision that rebuilds the index CONCURRENTLY under a "
        "new name before dropping the old one, with the same downgrade guard. Confirm `slot_holds` (created by "
        "E14-S04-T01 in revision 0017) kind `his` with "
        "`ux_slot_holds_idempotency` and `appointments.his_sync_status` values (`hold_requested`, `held`, "
        "`confirm_requested`, `confirmed`, `release_pending`, `released`, `failed`). Add a two-session concurrency test "
        "(one `pending_his`, one direct booking on the same slot). "
        "Done when: E04-S04-AC3 and AC5 states are guarded, proven by "
        "`apps/backend/tests/integration/test_slot_guard_pending_his.py`.",
        4,
        [3, 5],
        ["E04-S01-T01", "E14-S04-T01", "E14-S04-T09"],
    ),
    T(
        "BE",
        "Run the hold-and-confirm booking saga with `pending_his`, refusal handling and a desk work item",
        "In `apps/backend/src/clinic/scheduling/app/booking.py`, for a branch whose connector is master for slots: one "
        "transaction writes the appointment in `pending_his` with a `slot_holds` row (kind `his`) and emits "
        "`his.hold.requested`; the patient's Confirm emits `his.confirm.requested`; only a confirmed HIS appointment "
        "sets `booked`, stores `his_appointment_id` and sends the confirmation. A refused hold sets `his_rejected`, "
        "returns `SLOT_TAKEN` with up to 5 fresh slots and re-pulls that doctor's `his_slots`. No answer within 8 s on "
        "each of 2 attempts (8 s per attempt) keeps `pending_his` (never `booked`), tells the patient the hospital will confirm with its "
        "phone number, and opens a `handoff_tickets` row (reason `his_unavailable`) in the `his_exceptions` work queue. "
        "Done when: E04-S04-AC1, AC2 and AC3 pass `apps/backend/tests/integration/test_his_hold_confirm.py`.",
        8,
        [1, 2, 3],
        ["T01", "E04-S03-T04", "E06-S03-T01"],
    ),
    T(
        "INT",
        "Carry out HIS hold, confirm and compensating release with idempotency keys",
        "Handle `his.hold.requested`, `his.confirm.requested` and `his.release.requested` on `connector-sync` in "
        "`apps/backend/src/clinic/integration/app/his_booking.py`: `CallPolicy` `his.hold` (8 s per attempt, 2 attempts; the backlog now sets 8 s per attempt where LLD 10.12 had an 8 s budget for both); "
        "hold key = our hold id, confirm key = our appointment id; after a timeout ask the HIS by key before any retry; "
        "a confirm failure after a good hold calls `cancel_appointment` with the same hold key and the patient is never "
        "told `confirmed`; a double tap or client retry yields one HIS appointment. "
        "Done when: E04-S04-AC1, AC4 and AC5 pass with the contract-test double of the adapter.",
        8,
        [1, 4, 5],
        ["T02", "E04-S05-T01"],
    ),
    T(
        "BE",
        "Reconcile `pending_his` bookings every minute for up to 15 minutes",
        "Register `his.reconcile_pending` (every minute, per tenant; LLD 8.5) in "
        "`apps/backend/src/clinic/integration/jobs.py`: for each `pending_his` appointment ask the HIS by key, then "
        "complete or compensate; retry hold-and-confirm for up to 15 minutes; on success send the confirmation "
        "template; otherwise leave the work item to staff. Status guard on the appointment makes runs idempotent. "
        "Done when: E04-S04-AC6 passes `test_his_hold_confirm.py::test_reconcile_pending` with a frozen clock.",
        4,
        [6],
        ["T03"],
    ),
    T(
        "SEC",
        "Review the hold-and-confirm saga for integrity and failure safety",
        "Review idempotency keys, compensation, the never-confirmed-before-HIS rule, breaker behaviour and that no "
        "booking is lost or duplicated under retries. Verifies CTL-24, CTL-27 and CTL-33. "
        "Done when: E04-S04-AC3, AC4 and AC5 are confirmed with no open high finding.",
        3,
        [3, 4, 5],
        ["T03", "T04"],
    ),
    T(
        "DOC",
        "Document `pending_his`, `HIS_UNAVAILABLE` and the desk work item",
        "Update `docs/api/staff-api.md` and `docs/api/patient-api.md` with the `pending_his` status and "
        "`HIS_UNAVAILABLE`, and add the desk procedure for HIS work items to `docs/operations/runbook.md`. "
        "Done when: the documents cover E04-S04-AC3 and AC6.",
        1,
        [3, 6],
        ["T04"],
        BEE,
    ),
    T(
        "QA",
        "Automate hold-and-confirm criteria with failure injection and a sandbox latency run",
        f"Integration tests ({PG}) with the adapter double injecting refusals, timeouts and confirm failures: happy "
        "path ordering and HIS id stored (AC1); refusal with 5 fresh slots and re-pull (AC2); timeout leaves "
        "`pending_his`, patient message and work item (AC3); compensation with the same key (AC4); two concurrent "
        "Confirms give one HIS appointment (AC5); reconcile within 15 minutes (AC6). A latency run on the chosen "
        "vendor's sandbox records p95 under 3 s for AC1 in the QA report with the vendor named (vendor not yet "
        "chosen, E04-S05). "
        "Done when: E04-S04-AC1 to AC6 pass.",
        12,
        [1, 2, 3, 4, 5, 6],
        ["T03", "T04"],
    ),
)

S05 = story(
    "E04-S05",
    T(
        "INT",
        "Write the shared HIS connector contract suite",
        "Add `apps/backend/tests/contract/his_connector_suite.py`, parametrised by adapter and target: the vendor "
        "sandbox or, for a vendor without one, recorded vendor responses that the hospital's IT admin signs off "
        "(the sign-off is stored with the suite report): "
        "`list_practitioners`, `list_slots`, `hold_slot`, `confirm_slot`, `cancel_appointment`, `find_patient` and "
        "`upsert_patient`, each with happy, timeout, 4xx and 5xx paths mapped to the `ConnectorError` types of LLD "
        "10.8; the publish step refuses an adapter version without a passing suite report. "
        "Done when: E04-S05-AC1 passes for the FHIR adapter and the suite fails a deliberately broken adapter.",
        8,
        [1],
        ["E04-S03-T03"],
    ),
    T(
        "DB",
        "Store the certification checklist and allowed hosts per adapter version",
        "In platform revision p004 add `connector_types.certification_doc jsonb` (data LLD 3.14; sandbox and production "
        "endpoints, auth method, rate limits, field coverage, evidence links) and `connector_types.allowed_hosts_doc "
        "jsonb` (hosts per environment). Reversible. "
        "Done when: E04-S05-AC2 and AC5 data is storable, covered by `test_migrations.py`.",
        2,
        [2, 5],
        ["E04-S01-T01"],
    ),
    T(
        "BE",
        "Publish adapter versions only with a complete checklist and upgrade tenants explicitly",
        "Serve `POST /api/ops/v1/connector-catalogue` (LLD 7.5, implementation engineer) in "
        "`apps/backend/src/clinic/integration/api/ops.py`: a version is published only with a complete checklist and a "
        "passing contract-suite report. Add `POST /api/v1/connectors/{connector_id}/upgrade` (step-up): a tenant moves "
        "to a newer version only after a passing test connection on it; until then it keeps its pinned "
        "`adapter_version`. "
        "Done when: E04-S05-AC2 and AC3 pass `apps/backend/tests/integration/test_connector_catalogue.py`.",
        6,
        [2, 3],
        ["T01", "T02"],
    ),
    T(
        "INT",
        "Reject unexpected vendor responses whole and confine sandbox connectors to sandbox hosts",
        "Add `apps/backend/src/clinic/integration/infra/adapters/base_rest.py`: strict response models; an unexpected "
        "field or type raises `SchemaRejected`, the record goes to `dead_letters` with a schema error, nothing is "
        "partially written, and an alert names the adapter version. The outbound HTTP client checks the target host "
        "against `allowed_hosts_doc` for the connector's environment before a socket opens, so a `sandbox` run cannot "
        "reach production. "
        "Done when: E04-S05-AC4 and AC5 pass adapter base tests.",
        6,
        [4, 5],
        ["T02"],
    ),
    T(
        "FE",
        "Show the connector catalogue and checklists in the operations console",
        "Build `apps/ops/app/connectors/page.tsx`: versions per HIS vendor, checklist completeness, contract-suite "
        f"result and which tenants use each version; {A11Y}. "
        "Done when: an implementation engineer can open a version's checklist (E04-S05-AC2).",
        6,
        [2],
        ["T03"],
        UI,
    ),
    T(
        "SEC",
        "Review adapter environment separation and response handling",
        "Review the egress allow-list per environment, credential separation between sandbox and production, and that "
        "schema rejection never writes partial data. Verifies CTL-05, CTL-25 and CTL-33. "
        "Done when: E04-S05-AC4 and AC5 are confirmed with no open high finding.",
        2,
        [4, 5],
        ["T04"],
    ),
    T(
        "DOC",
        "Write the HIS adapter guide and certification checklist template",
        "Write `docs/integration/his-adapter-guide.md`: the seven-method interface, capability flags, the contract "
        "suite, the checklist fields, publishing and tenant upgrades. "
        "Done when: the guide covers E04-S05-AC1 to AC3 and is reviewed by an implementation engineer.",
        4,
        [1, 2, 3],
        ["T03"],
        INTE,
    ),
    T(
        "QA",
        "Automate adapter reuse criteria",
        f"Tests ({PG}): contract suite gates publishing, against a vendor sandbox or signed-off recorded responses (AC1); incomplete checklist blocks a release (AC2); tenant "
        "stays on 1.2 after 1.3 is published until upgrade after a test (AC3); an unexpected field goes to dead letters "
        "with no partial write and an alert (AC4); a sandbox run to a production host is refused (AC5). "
        "Done when: E04-S05-AC1 to AC5 pass.",
        6,
        [1, 2, 3, 4, 5],
        ["T03", "T04"],
    ),
)

S06 = story(
    "E04-S06",
    T(
        "OPS",
        "Build, scan and run Open Integration Engine 4.7.0 privately with MLLP over VPN only",
        "Build OIE 4.7.0 from source on Java 17 (Docker Hub images stop at 4.5.2), scan it in the P7-S01 pipeline with "
        "zero critical CVEs, sign it, and run it as an ECS service in private subnets with no public port (BE-29); the "
        "admin password comes from Secrets Manager. Each connector gets a dedicated MLLP port reachable only through the "
        "hospital's Site-to-Site VPN or private link. Terraform in `infrastructure/terraform/modules/oie/`. "
        "Done when: E04-S06-AC5 holds in staging: scan report clean, no default admin password, no public port.",
        8,
        [5],
        ["P1-S02-T01", "P7-S01-T02", "P7-S02-T02"],
        OPSE,
    ),
    T(
        "INT",
        "Write OIE channel templates for ADT and SIU with ACK mapping",
        "Add version-controlled channel templates under `apps/backend/src/clinic/integration/oie/channels/` deployed by "
        "the pipeline: validate and transform ADT^A04, A08, A40 and SIU^S12 to S15 into JSON, post to "
        "`/v1/his/{connector_id}` with the HMAC signature and MSH-10 as the event id, and return ACK `AA` when stored, "
        "`AE` with the error segment on validation failure (nothing written), `AR` when the gateway refuses the facility. "
        "Done when: E04-S06-AC1, AC3 and AC6 pass channel tests with HL7 fixtures over MLLP in CI.",
        12,
        [1, 3, 6],
        ["T01"],
    ),
    T(
        "BE",
        "Verify HIS and OIE posts at the gateway and bind facilities to the connector's tenant",
        "In `apps/backend/src/clinic/integration/api/webhooks.py` serve `POST /v1/his/{connector_id}`: HMAC-SHA256 over "
        "timestamp and body with the connector's inbound secret (two values during rotation), timestamp within 5 "
        "minutes, `webhook_inbox` dedupe on MSH-10 with the tenant and message control id as idempotency key; a facility "
        "code not mapped to a branch of the connector's tenant is refused (ACK `AR`) and audited as "
        "`security.cross_tenant_denied`. "
        "Done when: E04-S06-AC1, AC3 and AC6 pass `apps/backend/tests/integration/test_his_webhook.py`.",
        6,
        [1, 3, 6],
        ["E04-S09-T02", "P4-S04-T02"],
    ),
    T(
        "BE",
        "Apply ADT and SIU messages with the HIS as master and turn A40 into a review item",
        "In the `inbox-integration` consumer (`apps/backend/src/clinic/integration/app/hl7_apply.py`): ADT^A04 and A08 "
        "register or update persons through the patients contract under E07 rules (no silent demographic overwrite); "
        "SIU^S12, S13, S14 and S15 create, reschedule, modify or cancel appointments with the HIS as master; patients "
        "are notified only for change types the tenant marks patient-facing in `connectors.settings_doc`; ADT^A40 never "
        "merges and opens a `merge_candidates` row with the HIS merge as evidence. "
        "Done when: E04-S06-AC2 and AC4 pass `apps/backend/tests/integration/test_hl7_apply.py`.",
        8,
        [2, 4],
        ["T03", "E07-S06-T03"],
    ),
    T(
        "SEC",
        "Review the HL7 path: OIE hardening, signatures and facility binding",
        "Review the OIE image and service (no public port, no default credentials, patched base), MLLP reachability "
        "only over VPN, gateway signature and replay window, and facility-to-tenant binding. Verifies CTL-04, CTL-28, "
        "CTL-30 and CTL-33. "
        "Done when: E04-S06-AC1, AC5 and AC6 are confirmed with no open high finding.",
        6,
        [1, 5, 6],
        ["T01", "T03"],
    ),
    T(
        "DOC",
        "Write the OIE runbook and hospital connection guide",
        "Add OIE operations (deploy channels, rotate secrets, read ACK errors) to `docs/operations/runbook.md`, "
        "`OIE_OUTBOUND_URL` and `HIS_WEBHOOK_MAX_SKEW_SECONDS` (LLD 11.2) to `apps/backend/.env.example`, and a hospital VPN and MLLP connection guide in "
        "`docs/integration/hl7-oie-guide.md`. "
        "Done when: the documents cover E04-S06-AC1 and AC5.",
        2,
        [1, 5],
        ["T02"],
        INTE,
    ),
    T(
        "QA",
        "Automate the HL7 criteria end to end through OIE",
        f"CI job that starts the OIE container and the stack ({PG}) and sends HL7 fixtures over MLLP: A04 and A08 stored "
        "with ACK `AA` and idempotent on repeat (AC1); S12 to S15 applied with patient notices only for patient-facing "
        "changes (AC2); invalid message gives `AE` and writes nothing (AC3); A40 opens a review item (AC4); image scan "
        "and port checks (AC5); tenant B facility code gives `AR` and an audit row (AC6). "
        "Done when: E04-S06-AC1 to AC6 pass.",
        12,
        [1, 2, 3, 4, 5, 6],
        ["T02", "T04"],
    ),
)

TASKS = S01 + S02 + S03 + S04 + S05 + S06
