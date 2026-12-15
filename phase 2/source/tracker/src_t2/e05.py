"""E05 SaaS operations console: stories S01-S06."""
from common import (BE, COMP, DBA, FEE, INTE, OPSE, UI, SECE, EP, EV, P, T, Story, ref)

PLT = "apps/backend/src/clinic/platform"
OPS_APP = "apps/ops/app"

# ---------------------------------------------------------------- E05-S01
s = Story("E05-S01", sec="operator access to tenant records (assignment-scoped) and evidence uploads",
          doc="ops API for tenants and onboarding, and the onboarding runbook")
db = s.t("DB", DBA, 4, "Create onboarding checklists and implementation-engineer assignments",
    f"Tenant revision: {T('onboarding_checklists')} per data LLD 3.4 (one row per branch or tenant-wide item, `UNIQUE NULLS NOT DISTINCT`); platform "
    f"revision: {T('platform.tenant_assignments')} (operator, tenant, assigned by, times; not in data LLD) for AC5. RLS T1 FORCE on the tenant table, "
    f"ops_all on the platform table. Done when: both revisions round-trip.", acs=[1, 5], deps=["P2-S01-T01"], tag="db")
be = s.t("BE", BE, 8, "Create tenants with legal details and a plan-driven checklist, and refuse activation while items are open",
    f"`{PLT}/app/onboarding.py`, `{PLT}/api/ops.py`: {EP('POST /api/ops/v1/tenants')} with legal name, plan, billing contacts (in "
    f"{T('platform.billing_entities')}) and first facility creates the tenant in `onboarding` (P2-S01) and generates the checklist from the plan's "
    f"features: DPA, GSTINs, WhatsApp INR billing, templates, branches, staff, data import, test bookings (AC1). The same job then "
    f"writes the tenant's root rows in its cluster as `clinic_maintenance` under the new tenant's context: the "
    f"{T('organisations')} row and one {T('tenant_counters')} row per counter, `next_value` 1, which reference allocation updates and "
    f"never inserts (data LLD 3.4, 4.3); two transactions, idempotent and retried until both exist. The DPA item is ticked automatically "
    f"with version and acceptor when E02-S10 records an acceptance (AC3). Before creating any tenant other than tenant 1 it reads "
    f"`alembic_version` on every cluster and refuses with 409 {P('isolation_gate_closed')}, creating nothing, while any is below "
    f"revision 0009 (gate G3, data LLD 4.2; AC7). Moving the tenant to `active` through "
    f"{EP('PATCH /api/ops/v1/tenants/{tenant_id}')} returns 409 {P('onboarding_incomplete')} listing open required items (AC4). Assignments via "
    f"{EP('PUT /api/ops/v1/tenants/{tenant_id}/assignments')} by the ops lead are audited, and an engineer opening an unassigned tenant gets 404 "
    f"(AC5). Every checklist change is audited and the chain admin sees progress at {EP('GET /api/v1/tenant/onboarding')} (AC6). Done when: AC1 and "
    f"AC3-AC7 pass in `apps/backend/tests/integration/platform/test_onboarding.py`.",
    acs=[1, 3, 4, 5, 6, 7], deps=[db, "P2-S01-T02", "P3-S08-T03", ref("E02-S10", "be"), ref("E02-S01", "chk"), "P2-S04-T10", "P2-S04-T05"],
    tag="be")
wa = s.t("BE", BE, 4, "Pass the WhatsApp checklist step only with INR-billing evidence",
    f"The WhatsApp item passes on an API check of the connected account's billing currency where E03-S01 can read it, otherwise on a screenshot "
    f"uploaded through a presigned S3 POST, malware-scanned, and approved by a second operator who is not the uploader, an uploader's own approval returning 403 {P('segregation_of_duties')} (AC2); Meta stops delivering "
    f"from non-INR India accounts on 1 January 2027. Done when: AC2 passes for the API path and for the two-person screenshot path.",
    acs=[2], deps=[be, ref("E03-S01", "be")], tag="wa")
fe = s.t("FE", FEE, 3, "Set up the ops console client and session for tenants and onboarding",
    f"`apps/ops` API client on `/api/ops/v1` with the operator session (separate Cognito pool, 15 min idle), CSRF and re-authentication; queries for "
    f"tenants and checklist. Done when: Vitest covers 404 for unassigned tenants and the `ONBOARDING_INCOMPLETE` list mapping.",
    acs=[4, 5], deps=[wa], tag="fe")
ui = s.t("FE", UI, 8, "Build tenant creation and the onboarding checklist in the ops and staff consoles",
    f"`{OPS_APP}/tenants/page.tsx` (create tenant form) and `{OPS_APP}/tenants/[id]/onboarding/page.tsx` (checklist with evidence, second-person "
    f"review, assignment); read-only progress on `apps/web/app/(staff)/settings/onboarding/page.tsx`. Done when: each checklist state renders with "
    f"text status and passes axe.", acs=[1, 2, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review ops onboarding for operator scoping and evidence integrity",
    "Check assignment-scoped access, that ops endpoints return no patient data, that the screenshot approver cannot be the uploader, and the upload "
    "pipeline. Verifies CTL-14, CTL-15 and CTL-55. Done when: findings fixed with tests.", acs=[2, 5], deps=[wa])
s.t("DOC", OPSE, 2, "Document ops tenant and onboarding endpoints and the onboarding runbook",
    "New `docs/api/ops-api.md` for the tenant and onboarding endpoints; `docs/operations/runbook.md` onboarding section including the INR "
    "evidence rule and the 31 December 2026 deadline. Done when: both exist.", acs=[1, 2], deps=[wa])
s.qa(6, "Automate: AC1 tenant in `onboarding` with a plan-driven checklist; AC2 INR evidence by API and by reviewed screenshot; AC3 DPA step ticked on "
    "acceptance; AC4 409 with open items; AC5 unassigned engineer 404 and audited assignment; AC6 audit and chain-admin progress view; AC7 409 "
    "isolation_gate_closed and nothing created while a cluster is below 0009. Backend in "
    "`apps/backend/tests/integration/platform/test_onboarding.py`, Playwright `apps/ops/tests/e2e/onboarding.spec.ts`. Done when: all seven criteria "
    "pass in CI.", deps=[wa, ui])

# ---------------------------------------------------------------- E05-S02
s = Story("E05-S02", sec="file uploads and tenant binding of imported reference data",
          doc="spreadsheet template and import endpoints")
db = s.t("DB", DBA, 4, "Create onboarding imports and external ids for idempotent re-imports",
    f"Tenant revision: {T('onboarding_imports')} per data LLD 3.4 and the `external_id` columns and keys of data LLD 3.4 (`ux_branches_tenant_external`, "
    f"`ux_doctors_tenant_external`, `ux_doctor_schedules_tenant_external`, built in 0011) on {T('branches', 'doctors', 'doctor_schedules')}, adding any that revision 0011 did not create (AC4). Done when: the revision round-trips and duplicate external ids "
    f"are refused per tenant only.", acs=[4, 6], deps=[ref("E05-S01", "db"), ref("E01-S01", "db")], tag="db")
be = s.t("BE", BE, 8, "Validate uploaded spreadsheets in a dry run with per-row reasons and console rules",
    f"`{PLT}/app/imports.py` and a worker on the `exports` queue: {EP('POST /api/ops/v1/tenants/{tenant_id}/imports')} takes a presigned upload; "
    f"files over 10 MB, XLSX files with macros (`vbaProject.bin` or macro-enabled content types) and files flagged by the malware scan are rejected "
    f"with 422 {P('import_file_invalid')} before any row is read (AC2). The dry run reports rows to create, update and reject with a reason each, and "
    f"writes nothing (AC1); rows are validated with the org domain rules (roster overlap, invalid time zone, unknown department once `F1.departments` "
    f"exists, E01-S03 in R2; before that the specialty column is kept as text) so bad rows are rejected and the rest stay importable (AC3); a row "
    f"referencing another tenant's id is rejected as unknown (AC6). Done when: AC1-AC3 and AC6 pass in "
    f"`apps/backend/tests/integration/platform/test_import_dry_run.py` with the 3-branch, 80-doctor template fixture.",
    acs=[1, 2, 3, 6], deps=[db, "P2-S07-T02"], tag="be")
ap = s.t("BE", BE, 6, "Apply confirmed imports idempotently with audit and file deletion after 30 days",
    f"Confirming applies one transaction per branch through the org services; rows match by `external_id`, so a second run of the same file changes "
    f"nothing (AC4). An audit row keeps file SHA-256, counts and actor, and the S3 object is deleted 30 days after apply or discard (Proposed) by a "
    f"lifecycle rule plus clearing `object_key` (AC7). Done when: AC4 and AC7 pass in `apps/backend/tests/integration/platform/test_import_apply.py`.",
    acs=[4, 7], deps=[be], tag="apply")
it = s.t("INT", INTE, 6, "Feed the same dry run from the tenant's HIS connector and keep HIS record ids",
    f"`{PLT}/app/import_sources.py`: an `ImportSource` port with `SpreadsheetSource` and `ConnectorSource`; the connector source pulls branches, "
    f"departments, doctors and schedules through the integration contract (`Connectors.pull`), runs the same dry run and stores HIS record ids in "
    f"{T('connector_mappings')} as `external_code` (entities branch, department, doctor, schedule) for later sync (AC5). The live HIS path needs the integration hub (E04-S01, E04-S03, R2), so in R1 it is proven "
    f"against a fake HIS adapter at the connector boundary. Done when: AC5 passes with the fake adapter and the same preview output.",
    acs=[5], deps=[ap], tag="int")
fe = s.t("FE", FEE, 3, "Add the import upload, preview and confirm client in the ops console",
    "Presigned upload, polling of import status, preview pagination and confirm with `Idempotency-Key`. Done when: Vitest covers upload failure "
    "codes and the confirm call.", acs=[1, 2, 4], deps=[it], tag="fe")
ui = s.t("FE", UI, 8, "Build the import preview screen with per-row reasons",
    f"Import tab in `{OPS_APP}/tenants/[id]/onboarding/page.tsx`: template download, upload, source choice (spreadsheet or HIS), counts and a table "
    f"of rows to create, update and reject with reasons, no patient rows. Done when: AC1 and AC3 previews render and pass axe.",
    acs=[1, 3, 5], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review the import pipeline for file risks and tenant binding",
    "Test zip bombs, macro-enabled files renamed to .xlsx, formula injection in reject reports, oversize uploads and foreign ids. Verifies CTL-55, "
    "CTL-21 and CTL-15. Done when: findings fixed with tests.", acs=[2, 6], deps=[ap])
s.t("DOC", BE, 2, "Publish the spreadsheet template and document import endpoints",
    "Template columns and validation rules in `docs/operations/onboarding-import-template.md` and the import endpoints in `docs/api/ops-api.md`. "
    "Done when: both exist and the template file matches.", acs=[1, 3], deps=[it])
s.qa(8, "Automate: AC1 dry run counts and reasons with nothing written; AC2 three rejected files; AC3 bad rows rejected and the rest importable; "
    "AC4 second run changes nothing; AC5 fake-HIS import keeps HIS ids; AC6 foreign id rejected; AC7 audit row and 30-day deletion. Done when: all "
    "seven criteria pass in CI.", deps=[it, ui])

# ---------------------------------------------------------------- E05-S03
s = Story("E05-S03", sec="function-level authorization for go-live and pause", doc="go-live and pause endpoints and the pause runbook")
be = s.t("BE", BE, 8, "Gate branch go-live on its checks and require chain-admin approval",
    f"`{PLT}/app/golive.py` `Onboarding.golive_check(branch)`: doctors and schedules loaded, a test booking and cancellation on each enabled channel, "
    f"emergency number and privacy contacts set (E02-S01), staff signed in with MFA (P3-S02-T05's {EP('GET /api/v1/compliance/mfa-coverage')}); it returns the missing items and the go-live page enables 'Go "
    f"live' only when none remain (AC1). {EP('POST /api/ops/v1/tenants/{tenant_id}/go-live')} by the engineer plus "
    f"the chain admin's {EP('POST /api/v1/branches/{branch_id}/activate')} (the one branch transition, which E01-S02 extends in R3) opens that branch's channels, records `went_live_at` and emits "
    f"{EV('branch.went_live')}; other branches are unchanged (AC2). Callers without the chain-admin or implementation role get 403 (AC5). Done when: "
    f"AC1, AC2 and AC5 pass in `apps/backend/tests/integration/platform/test_golive.py`.",
    acs=[1, 2, 5], deps=[ref("E05-S01", "be"), ref("E01-S01", "be"), "P3-S02-T05"], tag="be")
ps = s.t("BE", BE, 6, "Pause and resume a branch's patient channels and answer held messages in order",
    f"{EP('POST /api/v1/branches/{branch_id}/pause', 'POST /api/v1/branches/{branch_id}/resume')} set `branches.patient_channels_paused`; within 60 s "
    f"the inbound handler sends patients the branch phone number instead of the agent while staff consoles keep working, and the pause is audited "
    f"(AC3). Messages arriving during the pause are kept with their conversation and answered in arrival order on resume through the agent-turns "
    f"FIFO queue (AC4). Same role rule as go-live (AC5). Done when: AC3 and AC4 pass in `apps/backend/tests/integration/platform/test_branch_pause.py`.",
    acs=[3, 4, 5], deps=[be], tag="pause")
fe = s.t("FE", FEE, 3, "Add go-live, approval and pause client in both consoles",
    "Mutations with re-authentication and `Idempotency-Key`; polling of the check list. Done when: Vitest covers the 403 and missing-items states.",
    acs=[1, 5], deps=[ps], tag="fe")
ui = s.t("FE", UI, 6, "Build the branch go-live page and the pause switch",
    f"`{OPS_APP}/tenants/[id]/onboarding/page.tsx` go-live section with each check and its reason; chain-admin approval and 'Pause branch' on "
    f"`apps/web/app/(staff)/settings/branches/[branchId]/page.tsx` with a confirm dialog. Done when: states render and pass axe.",
    acs=[1, 2, 3], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review go-live and pause authorization",
    "Check role and scope on go-live, approval and pause, that one tenant's pause cannot touch another, and audit content. Verifies CTL-15. "
    "Done when: findings fixed with tests.", acs=[5], deps=[ps])
s.t("DOC", OPSE, 2, "Add go-live and pause to the runbook and API docs",
    "`docs/operations/runbook.md` (when and how to pause, what patients see), `docs/api/staff-api.md` and `docs/api/ops-api.md` endpoints. "
    "Done when: documented.", acs=[3], deps=[ps])
s.qa(6, "Automate: AC1 button disabled with missing checks listed; AC2 Whitefield live and others unchanged; AC3 patients get the branch phone "
    "within 60 s and staff work on; AC4 held messages answered in order; AC5 403 for other roles. Done when: all five criteria pass in CI.",
    deps=[ps, ui])

# ---------------------------------------------------------------- E05-S04
s = Story("E05-S04", sec="commercial prices and two-person control", doc="ops plan and price-book endpoints")
db = s.t("DB", DBA, 4, "Create versioned price books with a two-person publish check",
    f"Platform revision p003: {T('platform.price_books', 'platform.price_book_items')} per data LLD 3.2 (version per plan, status draft, submitted, "
    f"published, `approved_by_operator_id` distinct from `submitted_by_operator_id`, effective_from), prices and fees in integer paise and overage rates in integer micros of a rupee (shown and invoiced in paise), all with "
    f"CHECK >= 0 (AC1); "
    f"Plans and features "
    f"come from P2-S07. Done when: the revision round-trips and a self-approval insert fails.", acs=[1, 2, 3], deps=["P2-S07-T01"], tag="db")
be = s.t("BE", BE, 8, "Submit, approve and publish price books and propagate plan features within 60 seconds",
    f"`{PLT}/app/price_books.py`, {EP('GET /api/ops/v1/plans', 'POST /api/ops/v1/plans', 'POST /api/ops/v1/plans/{plan_id}/versions', 'POST /api/ops/v1/price-books/{price_book_id}/submit', 'POST /api/ops/v1/price-books/{price_book_id}/approve')}: "
    f"a second ops user must approve before publish, with an effective date, and the submitter's own approval returns 403 "
    f"{P('segregation_of_duties')} (AC1); editing a published book creates the next version and tenants "
    f"stay on their contracted version in {T('platform.subscriptions')} until renewal or a signed change (AC2); a negative or fractional paise amount, or a negative or fractional micros overage rate, returns "
    f"422 naming the field (AC3); publishing a plan's features emits {EV('tenant.entitlements_changed')} so P2-S07's cache applies them within 60 s "
    f"and the console comparison reads the same rows (AC4); {EP('GET /api/v1/tenant')} shows a hospital admin only its contracted prices (AC5). "
    f"Done when: AC1-AC5 pass in `apps/backend/tests/integration/platform/test_price_books.py`.",
    acs=[1, 2, 3, 4, 5], deps=[db], tag="be")
fe = s.t("FE", FEE, 3, "Add plan and price-book client in the ops console and plan view in the staff console",
    "Clients for both consoles; money inputs parsed to paise; approve disabled for the submitter. Done when: Vitest covers paise parsing.",
    acs=[1, 3], deps=[be], tag="fe")
ui = s.t("FE", UI, 6, "Build the plan and price-book editor and the tenant's plan view",
    f"`{OPS_APP}/plans/page.tsx`: plans, features, limits, allowances and overage rates per version with draft, submit and approve; staff "
    f"`apps/web/app/(staff)/settings/billing/page.tsx` plan section with the tenant's own prices. Done when: renders and passes axe.",
    acs=[1, 2, 5], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review price-book controls and price exposure",
    "Check the two-person rule cannot be bypassed through the API or by role change, and that no tenant can read drafts or other tenants' prices. "
    "Verifies CTL-14, CTL-15 and CTL-24. Done when: findings fixed with tests.", acs=[1, 5], deps=[be])
s.t("DOC", BE, 2, "Document plan and price-book endpoints and versioning",
    "`docs/api/ops-api.md`: endpoints, version and two-person rules. Prices themselves stay Not verified (decision 1 in the features doc). "
    "Done when: documented.", acs=[1, 2], deps=[be])
s.qa(4, "Automate: AC1 second-user approval and effective date; AC2 new version with tenants on their contract; AC3 422 naming the field for a paise price and a micros overage rate; AC4 "
    "entitlement change within 60 s and matching comparison; AC5 own prices only. Done when: all five criteria pass in CI.", deps=[be, ui])

# ---------------------------------------------------------------- E05-S05
s = Story("E05-S05", sec="tenant access tied to billing state and data export at termination",
          doc="subscription status endpoints and the suspension and termination runbook")
db = s.t("DB", DBA, 3, "Create subscriptions with one live row per tenant and a two-person status check",
    f"Platform revision p003: {T('platform.subscriptions')} per data LLD 3.2 (`ux_subscriptions_live`, `ck_subscriptions_two_person`, pilot end, "
    f"renewal date, `data_export_until`). Done when: the revision round-trips and an unapproved suspension insert fails.",
    acs=[1, 6], deps=[ref("E05-S04", "db")], tag="db")
be = s.t("BE", BE, 8, "Run the subscription lifecycle from pilot to termination with second-operator approval",
    f"`{PLT}/app/subscriptions.py` and daily job: a 90-day pilot (Proposed) becomes active with a signed order and starts billing on the start date, "
    f"otherwise it is suspended after 7 days' notice to the chain admin and billing contacts (AC1); an upgrade on day 16 of a 30-day month charges "
    f"the difference for 15 days on the next invoice, prorated by day (Proposed), and the new features turn on within 60 s (AC2); renewal reminders "
    f"at 60 and 30 days go to the account owner and billing contacts (AC3); every status change is audited with actor and reason and suspension or "
    f"termination needs a second operator (the requester's own approval returns 403 {P('segregation_of_duties')}; {EP('POST /api/ops/v1/tenants/{tenant_id}/suspend', 'POST /api/ops/v1/tenants/{tenant_id}/resume', 'POST /api/ops/v1/subscriptions/{subscription_id}/status-approvals')}) "
    f"(AC6). Emits {EV('tenant.suspended', 'tenant.resumed')}. Done when: AC1-AC3 and AC6 pass in "
    f"`apps/backend/tests/integration/platform/test_subscriptions.py` with a controllable clock.",
    acs=[1, 2, 3, 6], deps=[db, ref("E05-S01", "be"), ref("E01-S11", "rate")], tag="be")
sus = s.t("BE", BE, 6, "Keep safety and compliance paths working for suspended tenants and offer the termination export",
    f"A tenant-status guard in the assistant, booking and notification paths: when suspended, emergency replies, the hospital-phone fallback and "
    f"reminders for already-booked appointments continue, new AI bookings stop, staff sessions carry a suspension flag, and compliance endpoints keep "
    f"working (AC4). At termination (tenant status `offboarding`, then `closed`) the tenant can export CSV and JSON plus the E02-S09 audit export for 30 days (Proposed) through an OTP link to the "
    f"DPO; afterwards data is deleted under the retention rules and a deletion certificate is issued (data LLD 5.9) (AC5). Done when: AC4 and AC5 "
    f"pass in `apps/backend/tests/integration/platform/test_suspension.py`.",
    acs=[4, 5], deps=[be, ref("E02-S09", "exp"), ref("E02-S05", "be")], tag="sus")
s.t("FE", UI, 2, "Show the suspension banner in the staff console",
    "A persistent banner in the staff layout when the session carries the suspension flag, with the billing contact, using `packages/ui`. Added "
    "although the story lists no FE layer, because AC4 requires staff to see it. Done when: the banner renders with text and passes axe.",
    acs=[4], deps=[sus])
s.t("SEC", SECE, 3, "Review lifecycle controls and the termination export",
    "Check that the two-person rule holds for suspend and terminate, that a suspended tenant cannot reach blocked paths through another channel, "
    "and that the export link is OTP-bound and expires. Verifies CTL-14, CTL-56 and CTL-43. Done when: findings fixed with tests.",
    acs=[4, 5, 6], deps=[sus])
s.t("DOC", OPSE, 2, "Add suspension, resumption and termination to the runbook and ops API docs",
    "`docs/operations/runbook.md` steps and what keeps working; `docs/api/ops-api.md` status endpoints. Done when: documented.",
    acs=[4, 5, 6], deps=[sus])
s.qa(6, "Automate: AC1 pilot end with and without an order; AC2 15-day prorated difference and features within 60 s; AC3 60- and 30-day "
    "reminders; AC4 suspended tenant behaviour per path; AC5 30-day export then deletion and certificate; AC6 audit and second approval. Done when: "
    "all six criteria pass in CI.", deps=[sus])

# ---------------------------------------------------------------- E05-S06
s = Story("E05-S06", sec="file uploads (SVG), tax identity of each facility and tenant isolation of settings",
          doc="feature-switch, billing-profile and branding endpoints (tenant settings)")
gst = s.t("DOC", COMP, 2, "Confirm the GSTIN format and check-digit rule against the GST portal specification",
    "Before the billing-profile build task, record the GSTIN structure (state code, PAN, entity code, check digit) and the check-digit algorithm "
    "from the GST portal specification in `docs/compliance/gst-invoicing-rules.md`; the backlog marks the algorithm Not verified. Done when: the "
    "rule and its source are recorded and reviewed by a chartered accountant.", acs=[2], tag="gst")
db = s.t("DB", DBA, 4, "Create billing entities with GSTINs and tenant branding",
    f"Platform revision p003: {T('platform.billing_entities')} (legal name, GSTIN, state code, billing address and email, default flag) and the "
    f"`billing_entity_id` link on {T('platform.facilities')}; tenant revision: {T('tenant_branding')} per data LLD 3.4. Done when: revisions round-trip.",
    acs=[2, 3, 6], deps=[ref("E01-S11", "db"), ref("E05-S04", "db")], tag="db")
fs = s.t("BE", BE, 6, "Switch features within the plan with a 60-second effect and audit",
    f"`{PLT}/app/feature_switches.py`: {EP('GET /api/v1/feature-switches', 'PUT /api/v1/feature-switches/{feature_code}')} on {T('feature_switches')}: "
    f"switching off an entitled feature stops it for staff and patients within 60 s through the entitlement cache and is audited; features outside "
    f"the plan return 403 {P('feature_not_in_plan')} with an upgrade-request link (AC1). Another tenant's setting or facility id returns 404 (AC7). "
    f"Done when: AC1 and AC7 pass in `apps/backend/tests/integration/platform/test_feature_switches.py`.",
    acs=[1, 7], deps=[db, "P2-S07-T04"], tag="fs")
gb = s.t("BE", BE, 6, "Validate facility GSTINs and apply changes from the next invoice only",
    f"{EP('PUT /api/v1/tenant/billing-profile')}: a GSTIN that is not 15 characters or fails the format and check-digit rule returns 422 "
    f"{P('gstin_invalid')}; a state code different from the facility's state returns 422 {P('gstin_state_mismatch')}; nothing is saved (AC2). A "
    f"change applies from the next invoice, issued invoices never change, and the finance manager and SlotSense billing team are notified (AC3). "
    f"Done when: AC2 and AC3 pass in `apps/backend/tests/integration/platform/test_billing_profile.py`.",
    acs=[2, 3], deps=[db, gst], tag="gst_be")
br = s.t("BE", BE, 6, "Accept only safe logos, sanitise SVGs and propagate branding within 5 minutes",
    f"{EP('PATCH /api/v1/tenant/branding', 'POST /api/v1/tenant/branding/logo-uploads')}: a logo over 512 KB returns 413 "
    f"{P('payload_too_large')}, any type other than PNG or SVG returns 415 {P('unsupported_media_type')}, a file the malware scan flags returns 422, "
    f"and nothing is stored; accepted SVGs are sanitised (scripts, event handlers and external references removed) before use; metadata stripping "
    f"and the optimisation that keeps every rendered logo at most 200 KB are the shared step in E03-S10-T03, one logo rule for both stories (AC4). "
    f"Colours below 4.5:1 text contrast return a warning and patient pages use the accessible fallback text colour (AC5, frontend LLD 12.17). Saved "
    f"branding reaches the patient app and rendered templates within 5 minutes through {EV('tenant.settings_changed')} and P8-S02-T05's server-side "
    f"rendering (AC6). Done when: AC4-AC6 pass in `apps/backend/tests/integration/platform/test_branding.py`.",
    acs=[4, 5, 6], deps=[db, "P8-S02-T05"], tag="brand")
fe = s.t("FE", FEE, 3, "Add feature-switch, billing-profile and branding client",
    "Clients with If-Match; GSTIN pre-check (length and pattern only, server decides); logo upload through the presigned POST; mapping of the "
    "GSTIN codes to fields. Done when: Vitest covers the mappings.", acs=[2, 4], deps=[fs, gb, br], tag="fe")
ui = s.t("FE", UI, 8, "Build feature switches, GSTIN per facility and branding screens",
    "`apps/web/app/(staff)/settings/general/page.tsx` feature switches with 'Not in your plan'; `settings/billing/page.tsx` GSTIN per facility; "
    "`settings/branding/page.tsx` logo, colours with measured contrast and warning. Staff console keeps the product name 'SlotSense AI'. Done when: "
    "renders and passes axe.", acs=[1, 2, 4, 5], deps=[fe], tag="ui")
s.t("SEC", SECE, 4, "Review logo uploads, SVG sanitisation and settings isolation",
    "Test SVGs with scripts, `xlink:href`, `foreignObject` and external CSS; polyglot files; oversized and renamed files; cross-tenant ids. "
    "Verifies CTL-55, CTL-22 and CTL-15. Done when: findings fixed with tests.", acs=[4, 7], deps=[br])
s.t("DOC", BE, 2, "Document feature switches, billing profile and branding",
    "`docs/api/staff-api.md`: endpoints, GSTIN codes, logo limits and the 5-minute propagation. Done when: documented.", acs=[1, 2, 4], deps=[br])
s.qa(8, "Automate: AC1 switch off within 60 s and 'Not in your plan'; AC2 three invalid GSTINs; AC3 next-invoice rule and notifications; AC4 413, 415 and 422 "
    "refusals with nothing stored, a sanitised SVG and a rendered logo of at most 200 KB; AC5 warning and fallback colour; AC6 patient app shows new branding within 5 minutes; AC7 cross-tenant 404. "
    "Playwright `apps/web/tests/e2e/billing-branding.spec.ts`. Done when: all seven criteria pass in CI.", deps=[fs, gb, br, ui, ref("E03-S10", "logo")])
