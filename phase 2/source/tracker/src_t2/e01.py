"""E01 Multi-hospital, branch and department platform: stories S01-S06."""
from common import (BE, DBA, FEE, UI, SECE, QAE, EP, EV, P, T, Story, ref)

ORG = "apps/backend/src/clinic/org"

# ---------------------------------------------------------------- E01-S01
s = Story("E01-S01", sec="tenant isolation and audit of branch records",
          doc="new branch endpoints and problem codes in the staff API")
db = s.t("DB", DBA, 8, "Create `branches` and `doctor_branches` and point Phase 1 rows at branch 1 in revision 0011",
    f"Tenant revision `apps/backend/migrations/tenant/versions/0011_org.py` (LLD 4.6, E01-S01 part): create {T('branches', 'doctor_branches')} "
    f"(code, name, kind, address, state_code, pincode, phone, nullable IANA timezone, status `setup`/`active`/`inactive`, "
    f"`legal_entity_code`, `slot_master`, `price_master`, optional free-text `hfr_id`), RLS template T1 with FORCE, "
    f"`uq_branches_tenant_id_code`. Insert tenant 1's branch (code `main`, named from {T('clinic_settings')}, status `active`), link every doctor in "
    f"{T('doctor_branches')}, and add `branch_id` to {T('doctor_schedules', 'appointments', 'handoff_tickets', 'emergency_alerts')} with the "
    f"main-branch constant as default, then DROP DEFAULT in the same revision (rule M-7). The revision counts rows of each table before and after "
    f"and aborts on any difference. Downgrade drops the new columns and tables while only `main` exists. Departments, rosters' exclusion constraint "
    f"and fees are added by E01-S03, E01-S04 and E01-S05. Done when: AC1 holds on a seeded Phase 1 copy, proven by a seeded round trip in "
    f"`apps/backend/tests/integration/test_migrations.py` (upgrade, counts equal, downgrade, fingerprints equal).",
    acs=[1], deps=["P2-S04-T05", "P2-S05-T01"], tag="db")
be = s.t("BE", BE, 8, "Serve branch list and edit endpoints with field validation, audit and cache refresh",
    f"`{ORG}/domain/branch.py` (IANA zone via `zoneinfo`, E.164 phone, short-code pattern), `{ORG}/app/branches.py` (`Directory` service), "
    f"`{ORG}/infra/models.py`, `{ORG}/api/staff.py`: {EP('GET /api/v1/branches', 'PATCH /api/v1/branches/{branch_id}')} with If-Match. "
    f"Invalid time zone (for example `India/Delhi`), a duplicate short code in the tenant or a non-E.164 phone returns 422 {P('validation_error')} "
    f"with one `errors[]` entry per field and no write (AC2). Another tenant's branch id returns 404 {P('not_found')} and records "
    f"`security.cross_tenant_denied` (AC3). Each change writes audit action `branch.updated` with before and after hashes in the same unit of work and "
    f"emits {EV('tenant.settings_changed')} so the 30-second settings cache (Phase 1 `services/clinic_settings.py:35-48`) drops the branch at once; "
    f"message rendering reads the branch address through `Directory.branch()` so the next patient message carries the new address (AC4). "
    f"Done when: AC2-AC4 pass in `apps/backend/tests/integration/org/test_branches.py` against Postgres with RLS on.",
    acs=[2, 3, 4], deps=[db, "P2-S02-T01"], tag="be")
fe = s.t("FE", FEE, 3, "Add the branch API client, schemas and ETag handling to the staff console",
    "Generated client and zod schemas for the branch endpoints in `packages/api-client` and `packages/schemas` (frontend LLD 12.4), tenant- and "
    "branch-prefixed TanStack Query keys, If-Match on save with 412 shown as 'changed by someone else', and RFC 9457 `errors[]` mapped to form "
    "fields. Done when: Vitest unit tests cover the field-error mapping used by AC2 and the 412 path.",
    acs=[2], deps=[be], tag="fe")
ui = s.t("FE", UI, 6, "Build the branch list and branch details screens in English",
    "`apps/web/app/(staff)/settings/organisation/page.tsx` (branch list) and `apps/web/app/(staff)/settings/branches/[branchId]/page.tsx` "
    "(details form: name, short code, address, state, time zone, contact numbers, optional HFR ID) using `packages/ui` primitives and "
    "`packages/i18n` strings in en-IN (staff screens add Hindi in R2, frontend LLD 12.14). Every field has a visible label, errors are announced through an `aria-live` region and linked "
    "with `aria-describedby`, and text contrast is at least 4.5:1. Done when: AC5's keyboard, contrast and axe checks pass in CI with zero serious or critical "
    "findings, and AC2 errors render beside each invalid field.",
    acs=[2, 5], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review branch endpoints for object-level authorization and audit content",
    "Review `org/api/staff.py` and `org/app/branches.py`: branch id resolved only inside the caller's tenant and scope, 404 never reveals that "
    "another tenant's id exists, `security.cross_tenant_denied` carries actor, tenant, request id and IP, and audit rows hold hashes, not free text. "
    "Verifies CTL-15, CTL-16, CTL-17 and CTL-21. Done when: findings are fixed test-first and the cross-tenant case for branches is in the "
    "P2-S10 isolation suite.",
    acs=[3, 4], deps=[be])
s.t("DOC", BE, 2, "Document the branch endpoints and their problem codes",
    "Add the branch list and edit endpoints, the validated fields and the 404 rule to `docs/api/staff-api.md`; the OpenAPI document is generated "
    "from the same `@endpoint` metadata (backend LLD 6.2). Done when: the doc lists AC2's three field errors and AC3's 404 behaviour.",
    acs=[2, 3], deps=[be])
s.qa(6, "Automate: AC1 seeded migration round trip with per-table counts in `apps/backend/tests/integration/test_migrations.py`; AC2 one 422 "
    "case per invalid field and a no-write assertion in `apps/backend/tests/integration/org/test_branches.py`; AC3 tenant B branch id returns 404 "
    "and a security event, added to the P2-S10 isolation suite with the service filter removed; AC4 audit before/after hashes and the next "
    "patient message rendering the new address; AC5 Playwright `apps/web/tests/e2e/branches.spec.ts` with keyboard-only navigation and axe in "
    "English, plus the manual NVDA and TalkBack pass QA records for the release. Done when: all five criteria pass in CI against Postgres with RLS on.",
    deps=[be, ui])

# ---------------------------------------------------------------- E01-S02
s = Story("E01-S02", sec="plan-limit and function-level authorization on branch activation",
          doc="new add, activate and deactivate endpoints and problem codes")
db = s.t("DB", DBA, 2, "Index future slot-occupying appointments per branch for the deactivation check",
    f"Tenant revision: partial index `ix_appointments_tenant_id_branch_id_start_time` on {T('appointments')} (tenant_id, branch_id, start_time) "
    f"WHERE status IN ('pending_payment','pending_his','booked','booked_pay_at_counter'), built CONCURRENTLY; EXPLAIN on a 20-branch seed shows "
    f"an index scan for the count. Done when: AC4's count query uses the index and the revision round-trips.",
    acs=[4], deps=[ref("E01-S01", "db")], tag="db")
be1 = s.t("BE", BE, 6, "Add branches in `setup` status, hidden from patients and search, behind the chain entitlement",
    f"`{ORG}/app/branches.py`: {EP('POST /api/v1/branches')} creates a branch in status `setup` (AC1); patient API {EP('GET /api/patient/v1/tenant')}, "
    f"availability search and the assistant's branch list read only `active` branches. The endpoint requires feature `F1.chain`; Clinic and "
    f"Hospital tenants get 403 {P('feature_not_in_plan')} naming the feature (AC5, P2-S07). Audit action `branch.created`. "
    f"Done when: AC1 and AC5 pass in `apps/backend/tests/integration/org/test_branch_lifecycle.py`.",
    acs=[1, 5], deps=[ref("E01-S01", "be"), "P2-S07-T02"], tag="be1")
be2 = s.t("BE", BE, 8, "Activate and deactivate branches against the go-live checklist, the facility limit and future bookings",
    f"{EP('POST /api/v1/branches/{branch_id}/activate', 'POST /api/v1/branches/{branch_id}/deactivate')}: this story extends the single `activate` transition that E05-S03-T01 builds (RENAMES, backend gap fill): "
    f"activation calls the E05-S03 go-live gate "
    f"and returns 409 {P('golive_checklist_incomplete')} listing open items (AC2); it checks `Entitlements.limit('limit.branches')` and returns "
    f"409 {P('plan_limit_reached')} with the limit and the upgrade-request link (AC3, P2-S07). Deactivation counts future slot-occupying appointments and returns 409 {P('branch_has_future_appointments')} with "
    f"the count until it is zero (AC4); moving or cancelling them uses the existing reschedule and cancel paths, which notify patients. Each "
    f"transition writes audit `branch.activated`/`branch.deactivated` and outbox events {EV('branch.went_live', 'branch.deactivated')} in the same "
    f"transaction; the E01-S11 consumer turns them into facility status and facility-day usage (AC6). Done when: AC2-AC4 and AC6 pass in "
    f"`apps/backend/tests/integration/org/test_branch_lifecycle.py`, including a rollback test that leaves neither audit nor outbox row.",
    acs=[2, 3, 4, 6], deps=[be1, db, ref("E05-S03", "be"), ref("E01-S11", "be"), "P2-S07-T03"], tag="be2")
fe = s.t("FE", FEE, 3, "Wire add, activate and deactivate calls with problem-code mapping",
    "API client and mutations for the three endpoints with `Idempotency-Key` on POST, no optimistic update, and plain messages for "
    "`GOLIVE_CHECKLIST_INCOMPLETE` (open items list), `PLAN_LIMIT_REACHED` (limit and upgrade link), `BRANCH_HAS_FUTURE_APPOINTMENTS` (count) and "
    "`FEATURE_NOT_IN_PLAN` (frontend LLD 12.13). Done when: Vitest covers each mapping.",
    acs=[2, 3, 4, 5], deps=[be2], tag="fe")
ui = s.t("FE", UI, 6, "Add branch creation and activation controls to the organisation settings screen",
    "`apps/web/app/(staff)/settings/organisation/page.tsx`: 'Add branch' dialog, status pill per branch (text, not colour alone), 'Activate' and "
    "'Deactivate' with confirmation, facility count against the contracted limit, the open-items list, and the future-appointments count with a link "
    "to the schedule. 'Add branch' is hidden when the tenant lacks `F1.chain` (AC5). Done when: the screen renders each 409 state and passes axe "
    "with zero serious or critical findings.",
    acs=[1, 2, 3, 4, 5], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review entitlement and role checks on the branch lifecycle endpoints",
    "Try to activate as a branch admin, as a chain admin of another tenant and on a Clinic-plan tenant; try to exceed the facility limit with "
    "parallel activations (the limit check and the status change must be one transaction with a row lock). Verifies CTL-03, CTL-15 and CTL-24. "
    "Done when: no path activates a branch beyond the limit or without the chain-admin role, with tests for each attempt.",
    acs=[3, 5, 6], deps=[be2])
s.t("DOC", BE, 2, "Document branch add, activate and deactivate with their problem codes",
    "Add the three endpoints and `GOLIVE_CHECKLIST_INCOMPLETE`, `PLAN_LIMIT_REACHED`, `BRANCH_HAS_FUTURE_APPOINTMENTS` to `docs/api/staff-api.md`, "
    "and list the three codes for the error-code catalogue (backend LLD 11.1). Done when: the doc matches the generated OpenAPI.",
    acs=[2, 3, 4], deps=[be2])
s.qa(6, "Automate: AC1 new branch absent from the patient API, availability and assistant branch list; AC2-AC4 409 bodies (open items, limit and "
    "link, count) in `apps/backend/tests/integration/org/test_branch_lifecycle.py`; AC5 Clinic and Hospital tenants get 403 and Playwright shows no "
    "'Add branch' (`apps/web/tests/e2e/branch-lifecycle.spec.ts`); AC6 audit row and outbox usage event in the same transaction, absent after a forced "
    "rollback. Done when: all six criteria pass in CI.", deps=[be2, ui])

# ---------------------------------------------------------------- E01-S03
s = Story("E01-S03", sec="tenant isolation and plan gating of the department catalogue",
          doc="department endpoints, the mapping review list and the department tenant setting")
db = s.t("DB", DBA, 6, "Create `departments`, `branch_departments` and `doctor_departments`",
    f"Tenant revision after 0011: {T('departments', 'branch_departments', 'doctor_departments')} as in data LLD 3.4 (codes, `status` "
    f"active/inactive, `specialty_code` checked against {T('platform.specialties')}), RLS T1 with FORCE, composite tenant foreign keys, "
    f"`uq_departments_tenant_id_code`. {T('branch_departments')} is created without the pay-to-confirm columns: part t6's E19-S09-T01 adds "
    f"`pay_to_confirm`, `payment_hold_minutes` and the emergency-department guard trigger, depending on this task. Reversible: downgrade drops the "
    f"tables while no department exists. Done when: the revision round-trips "
    f"and the P2-S10 catalog check sees FORCE RLS on all three tables.",
    acs=[1, 3, 5], deps=[ref("E01-S01", "db")], tag="db")
mig = s.t("DB", DBA, 4, "Link Phase 1 free-text specialties to departments without guessing",
    f"Backfill in the same revision chain: for each tenant, a doctor whose `specialty` equals a department name case-insensitively gets a "
    f"{T('doctor_departments')} row; unmatched doctors keep their text and are listed by the review query; no department is created. The backfill "
    f"is idempotent and logs counts (linked, unmatched); downgrade deletes only backfilled links. Done when: AC2 holds on a seeded copy with one "
    f"matching, one differently cased and one unmatched specialty.",
    acs=[2], deps=[db], tag="mig")
be = s.t("BE", BE, 8, "Serve the department catalogue with starter list, branch switches and in-use protection",
    f"`{ORG}/app/departments.py`, `{ORG}/api/staff.py`: {EP('GET /api/v1/departments', 'POST /api/v1/departments', 'PATCH /api/v1/departments/{department_id}', 'DELETE /api/v1/departments/{department_id}', 'GET /api/v1/departments/mapping-review')}. "
    f"A new Hospital-plan tenant is offered the starter list from `platform.specialties` (Proposed list) to accept, rename or deactivate, and each "
    f"department is switched on per branch through {T('branch_departments')} (AC1). Delete of a department with linked doctors returns 409 "
    f"{P('department_in_use')}; deactivation hides it from new bookings and availability, leaving existing appointments unchanged (AC3). Requires "
    f"`F1.departments`: Clinic tenants get 403 {P('feature_not_in_plan')} and keep a single specialty label (AC4). Other tenant's id returns 404 (AC5). "
    f"Every change is audited (`department.created`, `department.updated`, `department.deactivated`) and department reads use the org directory "
    f"cache with a 30-second TTL, dropped on {EV('tenant.settings_changed')} (AC6). The mapping-review endpoint lists AC2's unmatched doctors. "
    f"Done when: AC1, AC3-AC6 pass in `apps/backend/tests/integration/org/test_departments.py`.",
    acs=[1, 3, 4, 5, 6], deps=[mig, "P2-S07-T02"], tag="be")
i18n = s.t("BE", BE, 3, "Store department names per language with English fallback",
    f"Department display names per locale in {T('translation_strings')} (staff-approved, E10 text rules); the chat renderer falls back to English "
    f"when a locale has no approved name, and the departments API marks missing translations per locale. Done when: AC7 passes in "
    f"`apps/backend/tests/integration/org/test_department_names.py` for a Hindi chat with one untranslated department.",
    acs=[7], deps=[be], tag="i18n")
fe = s.t("FE", FEE, 3, "Add department API client, cache invalidation and problem mapping",
    "Client and schemas for the department endpoints, mutations that invalidate department and doctor queries, mapping of `DEPARTMENT_IN_USE` and "
    "`FEATURE_NOT_IN_PLAN`. Done when: Vitest covers both mappings and the invalidation keys.",
    acs=[3, 4], deps=[be], tag="fe")
ui = s.t("FE", UI, 8, "Build the department catalogue, branch switches and mapping review screens",
    "Departments tab in `apps/web/app/(staff)/settings/organisation/page.tsx`: starter-list acceptance, rename, deactivate (delete offered only when "
    "unused), per-branch switches, the specialty mapping review list with 'Link to department', and a 'Missing Hindi name' marker per department. "
    "Hidden with the plan message on Clinic tenants. Done when: AC1, AC2 review list, AC3 and AC7 markers render and pass axe.",
    acs=[1, 2, 3, 4, 7], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review department endpoints for tenant isolation and plan gating",
    "Probe department ids across tenants and branch scopes, and call each endpoint on a Clinic-plan tenant. Verifies CTL-03, CTL-15 and CTL-16. "
    "Done when: every probe returns 404 or 403 as specified, with tests.", acs=[4, 5], deps=[be])
s.t("DOC", BE, 2, "Document department endpoints and the mapping review",
    "Department endpoints, `DEPARTMENT_IN_USE`, the starter list and the review list in `docs/api/staff-api.md`. Done when: the doc matches the "
    "generated OpenAPI.", acs=[1, 3], deps=[be])
s.qa(6, "Automate: AC1 starter list offered and per-branch activation; AC2 migration test (match, case-insensitive match, unmatched to review, no "
    "department created); AC3 409 on delete and hidden-from-booking after deactivate with existing appointments intact; AC4 Clinic-plan 403; "
    "AC5 cross-tenant 404 in the P2-S10 suite; AC6 audit row and change visible in chat and console within 30 s; AC7 English fallback and console "
    "marker. Backend in `apps/backend/tests/integration/org/`, Playwright `apps/web/tests/e2e/departments.spec.ts` with axe. Done when: all seven "
    "criteria pass in CI.", deps=[be, i18n, ui])

# ---------------------------------------------------------------- E01-S04
s = Story("E01-S04", sec="branch-scoped authorization and booking integrity on rosters",
          doc="roster endpoints, problem codes and the travel-buffer tenant setting")
db = s.t("DB", DBA, 4, "Add department, source and sync columns to rosters and branch scope to leave",
    f"`ex_doctor_schedules_no_overlap` already exists from E09-S01-T01 (R1), so this revision does not create it again. On {T('doctor_schedules')} "
    f"add the columns E01-S04 still needs (`department_id`, `source`, `synced_at`), and add a migration test proving the existing constraint has no "
    f"branch in its key, so a session overlapping another branch's session of the same doctor is refused (AC1). On {T('doctor_leaves')} add "
    f"`branch_id` (NULL = every branch), `from_time`, `to_time` with `ck_doctor_leaves_part_day` (AC3). Build time measured under rule M-3. Done "
    f"when: AC1's overlapping insert at a second branch fails with the constraint name and the revision round-trips.",
    acs=[1, 3], deps=[ref("E01-S03", "db"), "E09-S01-T01"], tag="db")
be = s.t("BE", BE, 8, "Save rosters per branch and department with overlap, travel-buffer, scope and HIS-master rules",
    f"`{ORG}/app/rosters.py`, `{ORG}/domain/roster.py`: {EP('PUT /api/v1/doctors/{doctor_id}/schedule')} per branch and department. The constraint "
    f"violation maps to 409 {P('roster_overlap')} naming the conflicting session (AC1); sessions at different branches closer than the tenant "
    f"setting `roster.travel_buffer_minutes` (Proposed default 30) return 409 {P('travel_buffer_too_short')}, same-branch sessions need no buffer "
    f"(AC2). A branch with `slot_master = 'his'` is read-only: edits return 409 {P('managed_by_his')} and reads include source and `synced_at` (AC6). "
    f"A branch admin scoped to another branch gets 404, and every permitted change writes audit `roster.changed` and emits {EV('roster.changed')} "
    f"(AC7). Bookings at any branch keep relying on the per-tenant slot guard (`ux_appointments_slot_active`, data LLD 4.7) and the booking service "
    f"maps its violation to 409 {P('slot_taken')} (AC5). Done when: AC1, AC2, AC5-AC7 pass in `apps/backend/tests/integration/org/test_rosters.py`.",
    acs=[1, 2, 5, 6, 7], deps=[db, "P3-S05-T02"], tag="be")
be2 = s.t("BE", BE, 6, "Apply leave across branches and send affected bookings to the reschedule queue",
    f"Availability in `apps/backend/src/clinic/scheduling/app/availability.py` excludes a doctor's slots on leave at every branch when "
    f"`doctor_leaves.branch_id` is NULL (AC3). {EP('POST /api/v1/doctors/{doctor_id}/schedule/preview')} lists booked appointments a roster change "
    f"would remove; saving with `confirm_affected=true` moves them to the front-desk reschedule work queue ({T('work_queues')}) and cancels nothing "
    f"(AC4); the same preview runs for leave through the existing {EP('POST /api/v1/doctors/{doctor_id}/leaves/preview')}. Done when: AC3 and AC4 pass "
    f"in `apps/backend/tests/integration/scheduling/test_roster_impact.py`.",
    acs=[3, 4], deps=[be], tag="be2")
fe = s.t("FE", FEE, 3, "Wire the roster editor data layer with preview, confirm and If-Match",
    "Query and mutation hooks for schedule, preview and leave; If-Match on save; mapping of `ROSTER_OVERLAP` (names the session), "
    "`TRAVEL_BUFFER_TOO_SHORT`, `MANAGED_BY_HIS` and 404. Done when: Vitest covers the preview-then-confirm sequence and each mapping.",
    acs=[1, 2, 4, 6], deps=[be2], tag="fe")
ui = s.t("FE", UI, 8, "Build the per-branch roster and leave editor with affected-booking confirmation",
    "Roster tab in `apps/web/app/(staff)/settings/doctors/[id]/page.tsx`: weekly sessions per branch and department with buttons and fields (no "
    "drag-only action, WCAG 2.5.7), leave with 'all branches' or one branch, a dialog listing affected bookings before confirm, and a read-only mode "
    "showing 'From HIS' and the last sync time. Done when: AC4's list and AC6's read-only state render and pass axe.",
    acs=[3, 4, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review roster endpoints for scope enforcement and race safety",
    "Check branch-scope enforcement on schedule, preview and leave endpoints, and that concurrent bookings at two branches cannot both win. "
    "Verifies CTL-15 and CTL-24. Done when: findings fixed with tests.", acs=[5, 7], deps=[be2])
s.t("DOC", BE, 2, "Document roster endpoints, codes and the travel-buffer setting",
    "Roster and preview endpoints, `ROSTER_OVERLAP`, `TRAVEL_BUFFER_TOO_SHORT`, `MANAGED_BY_HIS`, and the tenant setting "
    "`roster.travel_buffer_minutes` (Proposed default 30) in `docs/api/staff-api.md`. Done when: matches the generated OpenAPI.",
    acs=[1, 2, 6], deps=[be2])
s.qa(8, "Automate: AC1 overlap at another branch gives 409 naming the session; AC2 15-minute gap across branches refused and same-branch accepted; "
    "AC3 leave hides slots at every branch; AC4 preview lists 7 bookings and confirm queues them with nothing cancelled; AC5 two concurrent bookings "
    "of Dr Rao at one start time from two branches, exactly one wins and the other gets `SLOT_TAKEN` (asyncio gather against Postgres); AC6 HIS-mastered "
    "branch read-only with 409; AC7 out-of-scope edit 404 and audit rows. Backend in `apps/backend/tests/integration/org/test_rosters.py`, Playwright "
    "`apps/web/tests/e2e/rosters.spec.ts`. Done when: all seven criteria pass in CI.", deps=[be2, ui])

# ---------------------------------------------------------------- E01-S05
s = Story("E01-S05", sec="money values and tenant isolation of price lists",
          doc="fee endpoints and branch-override behaviour")
db = s.t("DB", DBA, 3, "Hold central fees with branch overrides and a most-specific-row lookup",
    f"On {T('fee_schedules')} (created by E09-S02) make `branch_id` NULL mean the central price, keep `fee_paise bigint CHECK >= 0`, and use the "
    f"coalesce-based `ex_fee_schedules_no_overlap` from data LLD 3.4; add the lookup query (doctor, then department, then branch override, then "
    f"central, by `effective_from` for the visit date) in `{ORG}/infra/fees_repo.py` with `ix_fee_schedules_lookup` and EXPLAIN evidence. "
    f"Done when: the lookup returns the override at Whitefield and the central row at Koramangala for AC1's data.",
    acs=[1, 3], deps=[ref("E01-S03", "db"), "E09-S02-T01"], tag="db")
be = s.t("BE", BE, 6, "Serve the central price list with branch overrides, effective dates and HIS read-only mode",
    f"`{ORG}/app/fees.py` (`FeeMaster.fee_for`), {EP('GET /api/v1/fee-items', 'POST /api/v1/fee-items', 'PATCH /api/v1/fee-items/{fee_item_id}')} "
    f"(LLD names; table {T('fee_schedules')}). Amounts arrive as rupee strings, are parsed to integer paise and rejected with 422 "
    f"{P('validation_error')} for `-5`, `12.345` or text (AC2). A future-dated change keeps earlier bookings on the old fee and writes audit "
    f"`fees.price_changed` with before and after paise (AC3). When `branches.price_master = 'his'` writes return 409 {P('managed_by_his')} and reads "
    f"carry `source = his` and `synced_at` (AC4). Other tenant's item returns 404 (AC5). The assistant's fee tool calls `FeeMaster.fee_for` only, "
    f"so the model never computes a price (AC1). Done when: AC1-AC5 pass in `apps/backend/tests/integration/org/test_fees.py`.",
    acs=[1, 2, 3, 4, 5], deps=[db], tag="be")
fe = s.t("FE", FEE, 3, "Add fee client, paise formatting and validation helpers",
    "Client and schemas for fee endpoints; an `en-IN` currency formatter in `packages/i18n` that shows paise as rupees with Indian grouping "
    "(₹1,25,000.00) and a parser that refuses negatives, more than two decimals and text before sending. Done when: Vitest covers AC2's three "
    "inputs and the grouping example.", acs=[2], deps=[be], tag="fe")
ui = s.t("FE", UI, 6, "Build the price list screen with branch overrides and read-only HIS state",
    "Fees tab under `apps/web/app/(staff)/settings/doctors/page.tsx`: central rows and branch overrides side by side, effective-from dates, 'From HIS' "
    "and last sync time when read-only, table headers with `scope=\"col\"`, amounts read as rupees by screen readers. Done when: AC4 and AC6 render "
    "and pass axe with contrast at least 4.5:1.", acs=[4, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review fee endpoints for money integrity and isolation",
    "Check integer-paise handling end to end, refusal of tampered amounts, branch-scope and tenant isolation, and that no AI path writes or "
    "computes fees. Verifies CTL-15, CTL-21 and CTL-48. Done when: findings fixed with tests.", acs=[1, 2, 5], deps=[be])
s.t("DOC", BE, 1, "Document fee override and effective-date rules",
    "Fee endpoints, override precedence and the HIS read-only rule in `docs/api/staff-api.md`. Done when: matches the generated OpenAPI.",
    acs=[3, 4], deps=[be])
s.qa(6, "Automate: AC1 assistant fee tool returns ₹1,000.00 at Whitefield and ₹800.00 at Koramangala on 1 April with no LLM arithmetic; AC2 three "
    "422 cases; AC3 booking before the effective date keeps the old fee and audit shows before/after; AC4 HIS-mastered prices read-only; AC5 "
    "cross-tenant 404; AC6 Playwright `apps/web/tests/e2e/fees.spec.ts` with axe and screen-reader names, plus the manual NVDA and TalkBack pass QA records for the release. Done when: all six criteria pass in CI.",
    deps=[be, ui])

# ---------------------------------------------------------------- E01-S06
s = Story("E01-S06", sec="branch-scoped access to emergency alerts and handoff tickets with patient data",
          doc="ticket move endpoint and the central-queue and escalation tenant settings")
be = s.t("BE", BE, 6, "Route emergency alerts and handoff tickets by branch, with a central queue for chats without one",
    f"`apps/backend/src/clinic/channels/app/alerts.py` and `channels/app/handoffs.py`: the alert's `branch_id` comes from the conversation's chosen "
    f"branch or the channel route's default branch (P2-S03 {T('channel_routes')}); the emergency reply still goes out first, unchanged from "
    f"Phase 1; {EV('emergency.detected')} reaches only staff scoped to that branch or tenant-wide (AC1). A handoff from a chat with no branch goes to "
    f"the tenant's central queue in {T('work_queues')} (tenant setting `handoff.central_queue_id`) marked 'Branch not chosen' (AC2). Reading another "
    f"branch's alert by id returns 404 (AC5). Done when: AC1, AC2 and AC5 pass in `apps/backend/tests/integration/channels/test_branch_routing.py`.",
    acs=[1, 2, 5], deps=[ref("E01-S01", "be"), "P3-S05-T02", "P2-S03-T01"], tag="be")
be2 = s.t("BE", BE, 6, "Escalate unacknowledged alerts by SMS and let staff move tickets between branches",
    f"On alert creation write a {T('scheduled_jobs')} timer due after the tenant setting `emergency.escalation_minutes` (Proposed default 2); "
    f"`timers.fire_due` sends SMS to the branch's escalation contacts through the notification service (P4-S07), marks the alert escalated in the "
    f"console and writes audit `emergency_alert.escalated`; acknowledgement cancels the timer (AC3). {EP('POST /api/v1/tickets/{ticket_id}/move')} "
    f"with a required reason moves a ticket to another branch's queue and writes audit `handoff.moved` (AC4). Done when: AC3 and AC4 pass in "
    f"`apps/backend/tests/integration/channels/test_alert_escalation.py` with a controllable clock.",
    acs=[3, 4], deps=[be, "P4-S07-T01", "P4-S08-T02"], tag="be2")
fe = s.t("FE", FEE, 3, "Subscribe the attention panel to branch alert streams and add the move action",
    "SSE topic `alerts:<branch>` with event `alert.raised` (backend LLD 8.6, Proposed) for the user's branches with the 30 s polling fallback, and the "
    "move-ticket mutation with reason. Done when: Vitest covers reconnect and that out-of-scope branch topics are never requested.",
    acs=[1, 4], deps=[be2], tag="fe")
ui = s.t("FE", UI, 6, "Show branch, 'Branch not chosen' and escalation state in the attention panel and inbox",
    "`apps/web/features/today/attention-panel.tsx` and the inbox list: branch label per item, 'Branch not chosen' tag, escalated state, a move dialog "
    "with reason; new alerts announced with `role=\"alert\"` and shown with text and icon as well as colour. Done when: AC6 passes axe and a screen "
    "reader announcement check.", acs=[2, 3, 4, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review alert and ticket access by branch scope",
    "Probe alert and ticket ids across branches and tenants, and check that SSE topics refuse branches outside the session's scope. Verifies CTL-15, "
    "CTL-16 and CTL-37. Done when: findings fixed with tests.", acs=[1, 5], deps=[be2])
s.t("DOC", BE, 2, "Document the ticket move endpoint and the routing settings",
    "Move endpoint, `handoff.central_queue_id`, `emergency.escalation_minutes` and branch escalation contacts in `docs/api/staff-api.md`, and the "
    "escalation path in `docs/operations/runbook.md`. Done when: both docs updated.", acs=[2, 3, 4], deps=[be2])
s.qa(6, "Automate: AC1 alert visible only to Whitefield-scoped and tenant-wide staff with the emergency reply first; AC2 central queue with 'Branch "
    "not chosen'; AC3 escalation SMS and audit after 2 minutes on a fake clock; AC4 move audited and visible in Koramangala's queue; AC5 404 by id; "
    "AC6 Playwright `apps/web/tests/e2e/branch-alerts.spec.ts` checks role=alert announcement and text labels with axe, plus the manual NVDA and TalkBack pass QA records for the release. Done when: all six criteria "
    "pass in CI.", deps=[be2, ui])
