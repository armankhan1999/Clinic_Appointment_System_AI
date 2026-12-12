"""E01 Multi-hospital, branch and department platform: stories S07-S11."""
from common import (AIE, BE, DBA, FEE, UI, SECE, EP, EV, P, T, Story, ref)

ORG = "apps/backend/src/clinic/org"
PAT = "apps/backend/src/clinic/patients"
SCH = "apps/backend/src/clinic/scheduling"
AST = "apps/backend/src/clinic/assistant"
PLT = "apps/backend/src/clinic/platform"

# ---------------------------------------------------------------- E01-S07
s = Story("E01-S07", sec="personal data shared across branches and legal entities",
          doc="tenant setting share_patient_record_across_branches")
db = s.t("DB", DBA, 4, "Resolve the patient record group per branch and index the cross-branch appointment list",
    f"Use `record_group` on {T('patients', 'account_holders')} (revision 0013, E06-S01) with `ux_account_holders_tenant_phone` (tenant_id, "
    f"record_group, phone): add the security-invoker function `clinic.record_group_for(branch_id)` that returns the branch's `legal_entity_code` "
    f"when the {T('clinic_settings')} key `share_patient_record_across_branches` is off (default) and `default` when it is on, and the index "
    f"`ix_appointments_tenant_id_patient_id_start_time` on {T('appointments')} for the per-patient list across branches, with EXPLAIN evidence. "
    f"Reversible. Done when: AC1 and AC5 lookups resolve one holder per phone per group on a seeded two-entity chain.",
    acs=[1, 5], deps=[ref("E01-S01", "db"), "E06-S01-T01"], tag="db")
be = s.t("BE", BE, 8, "Use one patient record per tenant and record group, minimise other branches' appointments and audit those views",
    f"`{PAT}/app/registry.py` and `{SCH}/app/appointments_query.py`: registration and booking at any branch and channel reuse the holder and "
    f"patient found by phone within the tenant and record group, never creating a duplicate (AC1); {EP('POST /api/v1/persons/search')} returns only "
    f"the caller's tenant with no count or hint of other tenants (AC2); {EP('GET /api/v1/persons/{person_id}')} and {EP('GET /api/v1/appointments')} "
    f"show full appointments for the caller's branch scope and only branch, date and department for other branches, while call-centre and "
    f"chain-wide roles see the full list (AC3, Proposed minimisation); opening another branch's appointment writes audit "
    f"`patient.cross_branch_viewed` with viewer, branch and patient (AC4); a lookup that finds the phone only in another record group returns a "
    f"`records_not_shared` notice instead of the record (AC5). Done when: AC1-AC5 pass in `apps/backend/tests/integration/patients/test_chain_record.py`.",
    acs=[1, 2, 3, 4, 5], deps=[db, "P3-S05-T02"], tag="be")
s.t("FE", UI, 2, "Show minimised other-branch appointments and the 'Records not shared' notice",
    "On `apps/web/app/(staff)/patients/[personId]/page.tsx` render other-branch appointments as branch, date and department only, and the "
    "'Records not shared' notice in the patient search on `apps/web/app/(staff)/patients/page.tsx`. Added although the story lists no FE layer, "
    "because AC3 and AC5 are seen on these screens. Done when: both states render with text labels and pass axe.",
    acs=[3, 5], deps=[be])
s.t("SEC", SECE, 4, "Review cross-branch record sharing for minimisation, non-disclosure and audit",
    "Check that search across tenants leaks nothing (timing, counts, error text), that minimised fields cannot be fetched through another endpoint "
    "or an expand parameter, that the record-group setting cannot be changed by a branch admin, and that blind-index lookups stay per tenant. "
    "Verifies CTL-15, CTL-16, CTL-39 and CTL-42. Done when: findings fixed with tests.", acs=[2, 3, 4], deps=[be])
s.t("DOC", BE, 2, "Document the record-sharing setting and its DPO sign-off condition",
    "Describe `share_patient_record_across_branches` (default off), record groups by legal entity and the 'Records not shared' notice in "
    "`docs/api/staff-api.md`, with the note that the chain's DPO and counsel confirm the legal basis before it is switched on (Not verified). "
    "Done when: the setting and notice are documented.", acs=[5], deps=[be])
s.qa(6, "Automate: AC1 Whitefield patient books at Koramangala on WhatsApp and the desk with no new record; AC2 same phone in tenant B never "
    "returned, in the P2-S10 suite; AC3 Koramangala-scoped desk sees minimised rows while call-centre sees all; AC4 audit row per cross-branch view; "
    "AC5 second legal-entity group gets a separate record and the notice. Backend in `apps/backend/tests/integration/patients/test_chain_record.py`. "
    "Done when: all five criteria pass in CI.", deps=[be])

# ---------------------------------------------------------------- E01-S08
s = Story("E01-S08", sec="branch-scoped search results and neutral ranking (NMC)",
          doc="earliest-slot search endpoint and its ranking rule")
db = s.t("DB", DBA, 6, "Add the branch map link and index the cross-branch earliest-slot query",
    f"`latitude` and `longitude` on {T('branches')} come from E09-S03-T01 (R1) and are used for AC1's distance order; this revision adds only "
    f"`map_url` (with `ck_branches_map_url`, data LLD 3.4) if it is still missing, for E01-S09's map link. Write the earliest-slot query over {T('doctor_schedules', 'doctor_leaves', 'holidays', 'appointments', 'slot_holds', 'his_slots', 'branch_departments')} "
    f"in `{SCH}/infra/availability_repo.py` with the indexes it needs, and a seed of 20 branches and 300 doctors in "
    f"`apps/backend/tests/perf/seed_chain.py`. Done when: EXPLAIN on the seed shows index scans only and the query alone runs under 300 ms.",
    acs=[1, 2], deps=[ref("E01-S04", "db"), "P4-S08-T06", "E09-S03-T01"], tag="db")
be = s.t("BE", BE, 8, "Return the earliest slots per branch in neutral order, within the agent's scope",
    f"`{SCH}/app/availability.py` `Availability.earliest()` and {EP('GET /api/v1/availability/earliest')} (feature `F1.chain`): earliest free slots "
    f"per branch for a department and window, ordered by start time, then distance from the caller's chosen area (a branch or locality with "
    f"coordinates), then language match; fee, payment and any paid placement are not inputs to the sort (AC1, NMC Oct 2026). Results include only "
    f"branches in the agent's scope unless the role is chain-wide (AC5). A branch whose HIS connector health is down (E04-S10) returns its slots "
    f"marked `availability_unconfirmed` and not bookable instantly; other branches are unaffected (AC3). Done when: AC1, AC3 and AC5 pass in "
    f"`apps/backend/tests/integration/scheduling/test_earliest.py`.",
    acs=[1, 3, 5], deps=[db, ref("E01-S07", "be"), "E04-S10-T01"], tag="be")
be2 = s.t("BE", BE, 4, "Re-check the chosen slot at booking and return the next three options when it was taken",
    f"Booking from a search result goes through `{SCH}/app/booking.py` with the slot guard in the same transaction; a lost race returns 409 "
    f"{P('slot_taken')} with `alternatives` limited to the next 3 slots from the same search (AC4; the LLD allows up to 5). Done when: AC4 passes "
    f"in `apps/backend/tests/integration/scheduling/test_earliest_booking.py` with two concurrent bookings.",
    acs=[4], deps=[be], tag="be2")
fe = s.t("FE", FEE, 3, "Add the earliest-slot search client and result mapping",
    "Query hook with tenant- and branch-prefixed keys, area and language parameters, handling of `availability_unconfirmed` and of `SLOT_TAKEN` "
    "alternatives without losing the form. Done when: Vitest covers both states.", acs=[3, 4], deps=[be2], tag="fe")
ui = s.t("FE", UI, 8, "Build cross-branch earliest-slot search on the schedule screen",
    "Search panel on `apps/web/app/(staff)/schedule/page.tsx`: department, 'any branch', next 7 days, caller's area; results grouped per branch "
    "with 'Availability unconfirmed' as text; each slot's accessible name reads doctor, branch, date and time; English and Hindi. Done when: AC6 "
    "passes keyboard and axe checks with contrast at least 4.5:1.", acs=[3, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review earliest-slot search for scope leaks and ranking neutrality",
    "Check that out-of-scope branches never appear through parameters, that sort inputs exclude fee and payment fields, and that results carry no "
    "patient data. Verifies CTL-15 and CTL-19. Done when: findings fixed with tests.", acs=[1, 5], deps=[be2])
s.t("DOC", BE, 2, "Document the earliest-slot endpoint and its ranking rule",
    "Endpoint parameters, the three-key neutral order and the unconfirmed state in `docs/api/staff-api.md`. Done when: matches OpenAPI.",
    acs=[1, 3], deps=[be2])
s.qa(8, "Automate: AC1 ordering by time, distance, language with fee changes not affecting order; AC2 load test on the 20-branch, 300-doctor seed "
    "in `apps/backend/tests/perf/test_earliest_load.py` asserting p95 under 800 ms; AC3 HIS-down branch unconfirmed while others book; AC4 race "
    "returns 409 with 3 options; AC5 2-branch scope; AC6 Playwright `apps/web/tests/e2e/earliest-slot.spec.ts` with axe in English and Hindi, plus the manual NVDA and TalkBack pass QA records for the release. "
    "Done when: all six criteria pass in CI (AC2 in the nightly performance job).", deps=[be2, ui])

# ---------------------------------------------------------------- E01-S09
s = Story("E01-S09", sec="AI tool use over cross-branch slots and tenant-scoped branch names", doc=None)
tool = s.t("BE", BE, 6, "Expose a tenant-scoped earliest-slot tool to the assistant",
    f"New tool `find_earliest_slots` in `{AST}/tools/` following backend LLD 9.5: tenant and caller come from the session, never the model; it calls "
    f"`Availability.earliest()` with a 10 s budget; branch names are matched only against this tenant's active branches and an unknown name returns "
    f"the tenant's branch list (AC2); a failure or timeout returns a typed `unavailable` result (AC4); times are rendered in each branch's time "
    f"zone (AC5). Done when: tool contract tests in `apps/backend/tests/integration/assistant/test_find_earliest_slots.py` cover AC2, AC4 and AC5.",
    acs=[2, 4, 5], deps=[ref("E01-S08", "be")], tag="tool")
ai = s.t("AI", AIE, 8, "Add the branch-choice step to the booking subgraph with buttons and the Confirm gate",
    f"`{AST}/graph/booking.py`: for department requests with a place ('ortho tomorrow near Whitefield') call `find_earliest_slots`, render up to 3 "
    f"options as buttons (branch, doctor, date, time) by code, and book only after the patient taps Confirm (AC1, CTL-49). On `unavailable` reply "
    f"that slots cannot be checked now and give the chain's phone number (AC4). Unknown branch: say it was not found and list this tenant's branches "
    f"(AC2). Hindi labels and dates from staff-approved strings (AC5). Prompt changes are a new registered prompt version (P6-S05) with booking eval "
    f"scenarios added. Done when: the booking eval suite passes with the new scenarios in CI (P6-S06).",
    acs=[1, 2, 4, 5], deps=[tool, "P6-S05-T02", "P6-S06-T02"], tag="ai")
s.t("BE", BE, 3, "Put branch name, address and map link in the confirmation and 2-hour reminder",
    f"Confirmation and reminder templates in {T('message_templates')} gain branch name, address and `map_url` variables, filled by "
    f"`apps/backend/src/clinic/engagement/app/reminders.py` and the booking confirmation from the appointment's branch. Done when: AC3 passes in "
    f"`apps/backend/tests/integration/engagement/test_branch_in_messages.py` for both messages.",
    acs=[3], deps=[ref("E01-S08", "db")], tag="tmpl")
s.t("SEC", SECE, 3, "Review the branch-choice flow for prompt injection and cross-tenant leakage",
    "Try prompts that name other tenants' branches or ask to book without Confirm; check the tool allowlist, code-injected tenant and caller, and "
    "that replies never mention another tenant. Verifies CTL-47, CTL-48 and CTL-49. Done when: adversarial cases are added to the eval suite and pass.",
    acs=[1, 2], deps=[ai])
s.qa(6, "Automate: AC1 three button options from the tool and no booking before Confirm; AC2 unknown branch lists only this tenant's branches; "
    "AC3 confirmation and reminder carry branch, address and map link; AC4 tool timeout over 10 s gives the chain phone; AC5 Hindi labels and branch "
    "time zones. Integration tests in `apps/backend/tests/integration/assistant/` plus eval scenarios in the P6-S06 suite. Done when: all five "
    "criteria pass in CI.", deps=[ai])

# ---------------------------------------------------------------- E01-S10
s = Story("E01-S10", sec="AI suggestion to patients that must not name conditions",
          doc="tenant switch for the department guide")
ai = s.t("AI", AIE, 8, "Build the department guide subgraph that runs only after the emergency filter",
    f"`{AST}/graph/department_guide.py` and prompt `department_guide` v1 in `{AST}/prompts/` (registered in {T('platform.prompt_versions')}): "
    f"routed only after the deterministic emergency filter has passed, so an emergency message never reaches it (AC2, NFR-AI-2); structured output "
    f"is one department code from the branch's active departments plus a fixed 'Talk to the front desk' option; it never names a condition, "
    f"diagnosis or treatment; the patient chooses and the AI books nothing (AC1). Done when: unit tests in `apps/backend/tests/unit/assistant/` "
    f"cover routing order and output schema.",
    acs=[1, 2], deps=[ref("E01-S03", "be"), "P6-S02-T01", "P6-S05-T02"], tag="ai")
guard = s.t("AI", AIE, 4, "Drop suggestions outside the active departments and trace each suggestion",
    f"Post-call guard node in `{AST}/guards/`: a department not active at the branch is dropped and the patient gets the department list and the "
    f"front-desk option (AC4). The trace records prompt version and redacted input through P6-S04, and the patient's choice is stored on the "
    f"{T('agent_runs')} row for evaluation (AC6). Done when: guard tests and a trace assertion pass.",
    acs=[4, 6], deps=[ai, "P6-S04-T03"], tag="guard")
ev = s.t("AI", AIE, 6, "Add the 40-scenario department-guide evaluation to the CI gate",
    "Scenarios in English and Hindi in `apps/backend/tests/evals/department_guide/` (Proposed set, synthetic data): deterministic check that 100% of "
    "replies name no condition, diagnosis or treatment, and that at least 90% suggest an acceptable department (Proposed threshold); wired into the "
    "P6-S06 gate. Done when: AC3's gate fails a build below either threshold.", acs=[3], deps=[guard, "P6-S06-T03"], tag="eval")
sw = s.t("BE", BE, 3, "Let the tenant switch the department guide off within 60 seconds",
    f"Feature switch `assistant.department_guide` in {T('feature_switches')}, read through the entitlement cache (60 s); when off the assistant "
    f"shows the department list instead (AC5). Done when: AC5 passes in `apps/backend/tests/integration/assistant/test_department_guide_switch.py`.",
    acs=[5], deps=[ai, "P2-S07-T04"], tag="switch")
s.t("SEC", SECE, 3, "Review the department guide for clinical-advice and injection risks",
    "Check that emergency text cannot bypass the filter, that output schema enforcement and the guard stop free text, that redaction runs before "
    "the call, and that eval data are synthetic. Verifies CTL-46, CTL-47 and CTL-51. Done when: findings fixed and adversarial cases in the eval.",
    acs=[1, 2, 4], deps=[guard])
s.t("DOC", BE, 1, "Document the department guide switch",
    "Describe `assistant.department_guide` and the fallback in `docs/api/staff-api.md` (assistant settings). Done when: documented.",
    acs=[5], deps=[sw])
s.qa(4, "Automate: AC1 knee-pain message gets Orthopaedics plus the front-desk option and no booking; AC2 emergency phrase never calls the guide; "
    "AC3 eval gate run in CI with both thresholds; AC4 inactive department dropped; AC5 switch off gives the list within 60 s; AC6 trace has prompt "
    "version and redacted input and the choice is stored. Done when: all six criteria pass in CI.", deps=[ev, sw])

# ---------------------------------------------------------------- E01-S11
s = Story("E01-S11", sec="billing data and tenant isolation of the usage view",
          doc="runbook for facility-count reconciliation tickets")
db = s.t("DB", DBA, 4, "Create the platform facilities mirror",
    f"Platform revision `apps/backend/migrations/platform/versions/p003_commercial.py` (E01-S11 part): {T('platform.facilities')} (tenant, branch, "
    f"state_code, billing_entity_id, status setup/active/inactive, activated_on, deactivated_on, `ck_facilities_dates`), RLS T2 tenant_read plus "
    f"ops_all; tenant 1's `main` branch mirrored as active. Done when: the revision round-trips and a tenant role reads only its own rows.",
    acs=[4], deps=[ref("E01-S01", "db"), ref("E05-S07", "db")], tag="db")
be = s.t("BE", BE, 6, "Keep facilities in step with branch events and record one facility-day per active facility",
    f"`{PLT}/app/facilities.py`: an SQS consumer of {EV('branch.went_live', 'branch.deactivated')} updates {T('platform.facilities')} once per "
    f"event (consumer dedupe in {T('consumed_events')}). The `metering.rollup` job writes one `meter.facility_day` usage event per active facility per IST "
    f"day through `Metering.record_usage` with key `facility:<branch_id>:<date>`, skipping `setup` facilities and tenants with `is_canary` (AC1, "
    f"AC2). Done when: AC1's 10-20 March case yields 11 facility-days and AC2's exclusions hold in "
    f"`apps/backend/tests/integration/platform/test_facility_days.py`.",
    acs=[1, 2], deps=[db, ref("E05-S07", "be")], tag="be")
rate = s.t("BE", BE, 3, "Prorate facility charges by day from the price book",
    f"`{PLT}/domain/rating.py` `rate_facility_days()`: per-facility monthly price times facility-days over days in the month, in integer paise, "
    f"using the price book's `proration` rule (Proposed, E05-S04). Done when: unit tests cover AC1's 11 of 31 days and a full month.",
    acs=[1], deps=[be], tag="rate")
rec = s.t("BE", BE, 4, "Reconcile the facility snapshot with the console list and show tenants their own count",
    f"Nightly check in `{PLT}/jobs.py` compares active {T('platform.facilities')} with each tenant's active {T('branches')}; a mismatch opens a "
    f"reconciliation ticket in {T('platform.support_tickets')} raised by the system (AC3). {EP('GET /api/v1/tenant/usage')} returns the tenant's own "
    f"facility count per day and nothing from other tenants (AC4). Done when: AC3 and AC4 pass in "
    f"`apps/backend/tests/integration/platform/test_facility_reconcile.py`.",
    acs=[3, 4], deps=[be], tag="rec")
s.t("SEC", SECE, 2, "Review facility metering for tenant isolation and tamper resistance",
    "Check RLS on `platform.facilities` and `usage_events` for tenant roles, that only the consumer and scheduler can write facility usage, and "
    "that the usage view cannot be filtered to another tenant. Verifies CTL-16 and CTL-24. Done when: findings fixed with tests.",
    acs=[4], deps=[rec])
s.t("DOC", "slotsense-devops-engineer", 1, "Add the facility reconciliation ticket to the operations runbook",
    "In `docs/operations/runbook.md`: what a facility-count mismatch ticket means, how to compare `platform.facilities` with branches, and how to "
    "correct with reversing usage events. Done when: the runbook entry exists.", acs=[3], deps=[rec])
s.qa(4, "Automate: AC1 11 facility-days and prorated amount; AC2 canary and setup excluded; AC3 forced mismatch opens a ticket; AC4 chain admin "
    "sees own counts only, in the P2-S10 suite. Done when: all four criteria pass in CI.", deps=[rate, rec, ref("E05-S03", "be")])
