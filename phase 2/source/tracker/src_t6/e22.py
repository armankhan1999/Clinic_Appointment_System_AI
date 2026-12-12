"""E22 Chain analytics and NABH quality KPIs (R3).

Roll-ups are RLS tables in the `analytics` schema refreshed per tenant (data LLD 3.16,
DATA-A-09; coordinator ruling), not Postgres materialized views. The criteria's behaviours
are kept: no direct grant to `clinic_app`, reads only through tenant-filtered views or
functions, non-blocking refresh, a unique index per roll-up, Data as of on every page.
"""

from common import A11Y, PW_WEB, QA_BASE, Epic

EPIC = Epic("E22")
AN = "apps/backend/src/clinic/analytics"
ANA_UI = "apps/web/app/(staff)/analytics"

# ---------------------------------------------------------------- S01 tenant-safe roll-ups
s = EPIC.story("S01")
s.t("db", "DB", "DB", 8,
    "Create the remaining analytics roll-ups and export tables with SELECT-only app access under RLS",
    "Alembic revision in the 0026 group: `fact_bookings` and `fact_conversations` in schema "
    "`analytics` and `export_schedules`, `export_recipients`, `export_jobs` in `clinic`, as in data LLD "
    "3.16; `kpi_daily` and `fact_opd_visits` come from E13-S08-T01 and `fact_enquiries` from "
    "E12-S07-T01. Every analytics roll-up is an ordinary table refreshed per tenant (not a "
    "materialized view) with RLS T1 forced on the transaction's `app.tenant_id` and a unique index per "
    "roll-up (`uq_kpi_daily_cell`, the fact tables' primary keys). Grants, changed only through "
    "migrations: `clinic_app` and `clinic_analytics_ro` get SELECT only, so they read through the "
    "policy; INSERT, UPDATE and DELETE go only to the scheduler's refresh role `clinic_maintenance`. "
    "A query without tenant context raises SQLSTATE 42501 through `clinic.current_tenant_id()` "
    "(data LLD 2.4) and returns no rows. Aggregates hold counts, sums and pseudonymised keys "
    "(`patient_pseudo_id` HMAC) only; no name, phone, UHID or ABHA column. A CI catalog test fails on "
    "any analytics table without forced RLS and on any grant beyond SELECT to the application role. "
    "Reversible. Done when: AC1, AC2, AC5 and AC6 pass in "
    "`apps/backend/tests/integration/analytics/test_analytics_grants.py` and the analytics cases of "
    "the cross-tenant suite.",
    [1, 2, 5, 6], ["P2-S04", "P2-S10", "E13-S08-T01", "E12-S07"])
s.t("be", "BE", "BE", 8,
    "Refresh roll-ups per tenant every 15 minutes without blocking readers",
    f"`kpi.refresh` job in `{AN}/jobs.py` (backend LLD 8.5) run as `clinic_maintenance`, one "
    f"transaction per tenant with that tenant's context: delete the refreshed date range and insert "
    f"from source, so readers keep seeing committed rows; each run records start, end, rows and status "
    f"in `job_runs`; `refreshed_at` gives Data as of; a failed run rolls back, leaving the previous "
    f"rows and their as-of time; 2 consecutive failures for a tenant emit an alert. `{AN}/app/kpis.py` "
    f"reads the roll-ups through the forced tenant policy as `clinic_analytics_ro` (SELECT only), on "
    f"the read replica where the plan has one; a read without tenant context fails with 42501. Done "
    f"when: AC2, AC3, AC4 and AC6 pass in "
    f"`apps/backend/tests/integration/analytics/test_kpi_refresh.py` including a reader running during "
    f"a refresh.",
    [2, 3, 4, 6], [":db", "P4-S03", "P2-S09"])
s.t("ops", "OPS", "OPS", 4,
    "Route analytics reads to the replica where available and alert on refresh failures",
    "Terraform and configuration: replica connection for `clinic_analytics_ro` pinned to ap-south-1 "
    "where the plan has one (Not verified: replica availability on the chosen Supabase plan), "
    "CloudWatch alarm on 2 consecutive `kpi.refresh` failures for a tenant routed to on-call, refresh "
    "duration and rows on the operations dashboard, in `infrastructure/terraform/modules/observability/`. "
    "Done when: AC3 and AC4 alerting fires in staging on a forced failure and `terraform plan` is clean.",
    [3, 4], [":be", "P5-S04"])
s.t("sec", "SEC", "SEC", 3,
    "Security review of tenant-safe analytics",
    "Review: forced RLS on every roll-up table, SELECT-only grants to the application roles and "
    "writes only by the refresh role, 42501 and no rows without tenant context, grants only through "
    "migrations, pseudonymised keys only; verifies CTL-19, CTL-16, CTL-17 and "
    "CTL-42. Done when: the review note marks these verified for AC1, AC2, AC5 and AC6 with no open "
    "high finding.",
    [1, 2, 5, 6], [":db", ":be"])
s.t("doc", "DOC", "OPS", 1,
    "Add the analytics refresh runbook entry",
    "Runbook entry in `docs/operations/runbook.md`: refresh failure alert, how to read the as-of "
    "time, and how to re-run a tenant's refresh. Done when: AC4 operating steps are documented.",
    [4], [":ops"])
s.qa(8, "Automate E22-S01 acceptance tests for tenant-safe analytics",
     f"{QA_BASE}. Cases: every analytics roll-up table has forced RLS and `clinic_app` holds only "
     f"SELECT while INSERT, UPDATE and DELETE fail for it, every roll-up returns zero tenant B rows "
     f"under tenant A, a query with no tenant context raises 42501 and returns no rows, the per-tenant "
     f"refresh every 15 minutes leaves readers on the previous rows until commit and shows Data as of, "
     f"a failed refresh keeps older data and alerts after 2 failures, a column scan finds no names, "
     f"phones, UHIDs or ABHA numbers, refresh records, and the CI test fails on a table without forced "
     f"RLS or an extra grant. Done when: AC1-AC6 are automated and green in CI.",
     [":be", ":ops"])

# ---------------------------------------------------------------- S02 funnel
s = EPIC.story("S02")
s.t("be", "BE", "BE", 8,
    "Compute the patient funnel by branch, department and doctor with scoped access",
    f"Funnel metrics in `{AN}/app/metrics/funnel.py` refreshed into `kpi_daily` (enquiry from "
    f"`enquiries`, booking, arrival, no-show and follow-up from `fact_bookings`) and served by "
    f"`GET /api/v1/analytics/metrics/{{metric_key}}` with date range and channel filters (backend LLD "
    f"7.3): counts and conversion per branch, department and doctor, with a definitions link from "
    f"`GET /api/v1/analytics/catalogue`. Branch admins see only their branch; chain leadership sees "
    f"every branch of the chain. A branch ID of another tenant in the filters returns no data and "
    f"records security event `analytics.cross_tenant_filter`. Exports through "
    f"`POST /api/v1/analytics/exports` write audit `analytics.export`. Done when: AC1, AC2 and AC4 "
    f"pass in `apps/backend/tests/integration/analytics/test_funnel.py`.",
    [1, 2, 4], ["E22-S01:be", "E12-S06", "P3-S05"])
s.t("fe", "FE", "FE", 3,
    "Add shared analytics hooks for metric series, catalogue and exports",
    "`apps/web/features/analytics/api.ts`: metric series queries keyed by tenant, branch and filters, "
    "catalogue query, export mutation with Idempotency-Key and download; reused by every E22 screen. "
    "Done when: AC1 and AC4 data paths are covered by Vitest tests.",
    [1, 4], [":be"])
s.t("ui", "FE", "UI", 8,
    "Build the funnel screen with data-table alternatives",
    f"`{ANA_UI}/funnel/page.tsx`: stage counts and conversion per branch, department and doctor, date "
    f"and channel filters, definitions links, an equivalent data table for every chart, Data as of. "
    f"Meets {A11Y}. Done when: AC1-AC3 pass in `apps/web/tests/e2e/analytics-funnel.spec.ts` with "
    f"axe-core.",
    [1, 2, 3], [":fe"])
s.qa(6, "Automate E22-S02 acceptance tests for the patient funnel",
     f"{QA_BASE}; {PW_WEB}. Cases: stage counts and conversions against seeded data per filter, "
     f"definitions link per stage, branch admin sees only branch X and leadership sees all, tables "
     f"for charts, keyboard, contrast and axe checks in English and Hindi, tenant B branch ID returns no data and is "
     f"logged, audit `analytics.export`. Done when: AC1-AC4 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S03 utilisation
s = EPIC.story("S03")
s.t("be", "BE", "BE", 8,
    "Compute slot utilisation, no-show rate and waitlist backfill with low-volume marking",
    f"`{AN}/app/metrics/utilisation.py`: utilisation = booked slots / offered slots (from "
    f"`doctor_schedules`), no-show rate = no_show / (completed + no_show) as Phase 1 defines it "
    f"(GAP-24 in `docs/tracking/user-story-tracker.md`), backfill = freed slots filled from the "
    f"waitlist / freed slots (`waitlist_offers`), per doctor and session; rates under the tenant "
    f"minimum (default 20 appointments) marked Low volume; the CSV export carries the same numbers and "
    f"definitions with audit `analytics.export`; another tenant's doctor ID returns no data. Done "
    f"when: AC1-AC4 API paths pass in `apps/backend/tests/integration/analytics/test_utilisation.py`.",
    [1, 2, 3, 4], ["E22-S01:be", "E14-S04"])
s.t("ui", "FE", "UI", 6,
    "Build the utilisation screen",
    f"`{ANA_UI}/utilisation/page.tsx` using the shared analytics hooks: utilisation, no-show and "
    f"backfill per doctor and session, Low volume as text, export. Meets {A11Y}. Done when: AC1, AC2 "
    f"and AC4 pass in `apps/web/tests/e2e/analytics-utilisation.spec.ts` with axe-core.",
    [1, 2, 4], [":be", "E22-S02:fe"])
s.qa(4, "Automate E22-S03 acceptance tests for utilisation",
     f"{QA_BASE}; {PW_WEB}. Cases: the three formulas against seeded sessions, Low volume under 20, "
     f"CSV equals the screen with definitions, audit `analytics.export`, tenant B doctor returns no "
     f"data, keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC4 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S04 NABH KPI 22 and 23
s = EPIC.story("S04")
s.t("be", "BE", "BE", 8,
    "Report NABH KPI 22 from the E13 computation and KPI 23 only where LIS or RIS times exist",
    f"`{AN}/app/metrics/nabh.py`: KPI 22 per branch and month reads the same computation E13-S08 "
    f"uses (`fact_opd_visits`), so values equal the E13 figure exactly, with counts, exclusions and "
    f"the tenant target line (`kpi_targets`). KPI 23 uses `reports.diagnostic_wait_started_at` with "
    f"`diagnostic_wait_basis` (the diagnostic appointment time or the arrival at the lab or imaging "
    f"desk) and `reports.diagnostic_started_at`, applies the KPI 22 rules (scheduled time for "
    f"appointments, arrival for walk-ins, zero if started early), counts outpatients only "
    f"(`encounter_class = 'outpatient'`), lab and imaging only, monthly with no sampling, and counts "
    f"and lists tests without both times as exclusions; a branch whose LIS or RIS sends no "
    f"diagnostic-start times gets availability `not_available` in `kpi_daily` and shows Not available: "
    f"no diagnostic start events, never an estimate. PDF and CSV per branch "
    f"carry the formula, counts and data-as-of time, with audit `kpi.export`; branch admins see their "
    f"branch only; another tenant's branch returns no data. Done when: AC1-AC5 API paths pass in "
    f"`apps/backend/tests/integration/analytics/test_nabh_kpis.py`.",
    [1, 2, 3, 4, 5], ["E22-S01:be", "E13-S08-T02", "E22-S10:be", "E15-S06-T01", ":times"])
s.t("comp", "DOC", "COMP", 3,
    "Write the KPI 22 and KPI 23 definitions against NABH 6th edition PSQ.3c",
    "Formula text, inclusions, exclusions and the zero-if-early rule for KPI 22 and KPI 23 in "
    "`docs/compliance/nabh-kpi-22-23.md` and the analytics catalogue entries, with KPI 23 measured "
    "from the diagnostic appointment time or desk arrival to the diagnostic-start time (PO decision "
    "12 Dec 2026); the exact NABH KPI 23 definition is marked Not verified until the Quality and "
    "NABH coordinator confirms it against the NABH text. Done when: AC3 and AC4 definitions are "
    "approved and referenced by the export.",
    [3, 4], [])
s.t("ui", "FE", "UI", 6,
    "Build the NABH KPI screen per branch and month",
    f"`{ANA_UI}/nabh/page.tsx`: KPI 22 and KPI 23 per branch with target lines, counts, exclusions, "
    f"Not available text, PDF and CSV export. Meets {A11Y}. Done when: AC1, AC2, AC4 and AC5 pass in "
    f"`apps/web/tests/e2e/analytics-nabh.spec.ts` with axe-core.",
    [1, 2, 4, 5], [":be", "E22-S02:fe"])
s.qa(6, "Automate E22-S04 acceptance tests for NABH KPIs",
     f"{QA_BASE}; {PW_WEB}. Cases: KPI 22 equals the E13 figure for every branch, KPI 23 Not available "
     f"for a branch whose reports carry no diagnostic-start times and never estimated, KPI 23 with "
     f"seeded appointment-based and arrival-based tests including early starts counted as zero, "
     f"inpatients left out and tests missing a time listed as exclusions, PDF and CSV content, audit "
     f"`kpi.export`, branch admin scope, tenant B returns no data, keyboard, contrast and axe checks "
     f"in English and Hindi. Done when: AC1-AC5 are automated and green in CI.",
     [":ui", ":times"])
s.t("times", "INT", "INT", 6,
    "Carry LIS and RIS diagnostic wait-start and start times into `reports`",
    "Extend the E15-S06-T02 report mapping in the integration context so each outpatient lab or "
    "imaging result stores `diagnostic_wait_started_at` with `diagnostic_wait_basis` (the diagnostic "
    "appointment time, or the patient's arrival at the lab or imaging desk) and "
    "`diagnostic_started_at`, plus `encounter_class`, when the LIS or RIS sends them (data LLD 3.10, "
    "`ck_reports_kpi23`); a result without them leaves the columns NULL and never gets a guessed "
    "value. Not verified: which FHIR DiagnosticReport or HL7 v2 ORU fields each vendor uses for these "
    "times; the mapping is configured per connector (E04-S12). Done when: AC2 and AC3 inputs pass in "
    "`apps/backend/tests/integration/integration/test_kpi23_times.py` with FHIR and HL7 fixtures, "
    "including results without times.",
    [2, 3], ["E15-S06", "E04-S12"])

# ---------------------------------------------------------------- S05 revenue by channel
s = EPIC.story("S05")
s.t("be", "BE", "BE", 8,
    "Report revenue by booking channel from verified captures minus processed refunds",
    f"`{AN}/app/metrics/revenue.py`: revenue by channel (WhatsApp, web, voice, contact centre, "
    f"walk-in) and branch as INR from paise sums of webhook-verified captures (`payments.verified_via`) "
    f"minus processed `refunds`, refreshed into `kpi_daily.amount_paise`; reconciled and unreconciled "
    f"amounts shown separately from `reconciliation_runs` and `reconciliation_items`; users without a "
    f"finance or leadership role get 403 `FORBIDDEN`; exports write audit `analytics.export`; another "
    f"tenant's branch returns no data. Done when: AC1-AC4 API paths pass in "
    f"`apps/backend/tests/integration/analytics/test_revenue.py`.",
    [1, 2, 3, 4], ["E22-S01:be", "E19-S08:be"])
s.t("ui", "FE", "UI", 6,
    "Build the revenue by channel screen",
    f"`{ANA_UI}/revenue/page.tsx`: revenue by channel and branch in INR, reconciled and unreconciled "
    f"split, tables for every chart, export. Meets {A11Y}. Done when: AC1, AC2 and AC4 pass in "
    f"`apps/web/tests/e2e/analytics-revenue.spec.ts` with axe-core.",
    [1, 2, 4], [":be", "E22-S02:fe"])
s.t("sec", "SEC", "SEC", 2,
    "Review revenue reporting for role restriction and isolation",
    "Review: finance and leadership roles only (verifies CTL-15), tenant-safe reads (CTL-19), export "
    "audit (CTL-57). Done when: the review note marks these verified for AC3 and AC4.",
    [3, 4], [":be"])
s.qa(6, "Automate E22-S05 acceptance tests for revenue by channel",
     f"{QA_BASE}; {PW_WEB}. Cases: revenue per channel from verified captures minus processed "
     f"refunds, reconciled and unreconciled split, 403 for other roles, audit `analytics.export`, "
     f"tenant B returns no data, tables for charts, keyboard, contrast and axe checks in English and Hindi. Done when: "
     f"AC1-AC4 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S06 AI containment and cost
s = EPIC.story("S06")
s.t("be", "BE", "BE", 8,
    "Compute AI containment, handoff reasons and cost per booking from counted usage",
    f"`{AN}/app/metrics/ai.py`: containment = conversations ended without a handoff / all "
    f"conversations with handoff reasons per channel and branch (`fact_conversations`); cost per "
    f"booking = (AI token + messaging + voice-minute cost from `usage_events` and `ai_usage`) / "
    f"bookings made through AI channels, never estimated. No natural-language or text-to-SQL endpoint "
    f"exists (route inventory test). Exports write audit `analytics.export`; tenants never see "
    f"another tenant's costs. Done when: AC1, AC2, AC4 and AC5 API paths pass in "
    f"`apps/backend/tests/integration/analytics/test_ai_metrics.py`.",
    [1, 2, 4, 5], ["E22-S01:be", "E10-S11", "E05-S07-T02"])
s.t("ai", "AI", "AI", 6,
    "Aggregate Langfuse quality scores per tenant and month without transcript text",
    f"`{AN}/app/metrics/ai_quality.py` job pulling grounded-answer rate and staff-rated answer "
    f"quality per tenant and month from the self-hosted Langfuse API into `kpi_daily` counts only, no "
    f"transcript text; when Langfuse is unavailable the last stored scores stay with their date. Done "
    f"when: AC3 and AC5 pass in `apps/backend/tests/integration/analytics/test_ai_quality_scores.py` "
    f"with a fake Langfuse that fails.",
    [3, 5], [":be", "P6-S04"])
s.t("ui", "FE", "UI", 6,
    "Build the AI containment and cost screen",
    f"`{ANA_UI}/ai/page.tsx`: containment and handoff reasons, cost per booking, quality scores with "
    f"their date, tables for charts, export, and no free-text query box. Meets {A11Y}. Done when: "
    f"AC1-AC5 screen paths pass in `apps/web/tests/e2e/analytics-ai.spec.ts` with axe-core.",
    [1, 2, 3, 4, 5], [":ai", "E22-S02:fe"])
s.t("sec", "SEC", "SEC", 2,
    "Review AI analytics for transcript leakage and cost isolation",
    "Review: Langfuse aggregates hold no transcript text (verifies CTL-54), tenant-safe reads "
    "(CTL-19), no text-to-SQL surface (CTL-25). Done when: the review note marks these verified for "
    "AC3-AC5.",
    [3, 4, 5], [":ai"])
s.qa(6, "Automate E22-S06 acceptance tests for AI containment and cost",
     f"{QA_BASE}; {PW_WEB}. Cases: containment and handoff reasons against seeded conversations, cost "
     f"per booking from counted usage only, quality scores per month with no transcript text, no "
     f"free-text query route, last scores kept when Langfuse fails, tenant cost isolation, audit "
     f"`analytics.export`, keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC5 are automated and "
     f"green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S07 compliance view
s = EPIC.story("S07")
s.t("be", "BE", "BE", 8,
    "Compute consent, rights-request, complaint and ABHA linkage measures per branch",
    f"`{AN}/app/metrics/compliance.py`: consent capture rate and withdrawals (`consent_records`), "
    f"rights requests open and closed with age against 90 days and those over 75 days flagged at risk "
    f"(`rights_requests`), complaints closed within deadline (`complaints`), share of bookings with a "
    f"verified or created ABHA (`person_identifiers`); users without DPO, quality or chain-admin role "
    f"get 403 `FORBIDDEN`; exports write audit `analytics.export`; another tenant's branch returns no "
    f"data. Done when: AC1-AC4 API paths pass in "
    f"`apps/backend/tests/integration/analytics/test_compliance_view.py`.",
    [1, 2, 3, 4], ["E22-S01:be", "E02-S04", "E08-S10"])
s.t("ui", "FE", "UI", 6,
    "Build the compliance view",
    f"`{ANA_UI}/compliance/page.tsx`: the four measures per branch and month, at-risk requests "
    f"marked in text, export. Meets {A11Y}. Done when: AC1, AC2 and AC4 pass in "
    f"`apps/web/tests/e2e/analytics-compliance.spec.ts` with axe-core.",
    [1, 2, 4], [":be", "E22-S02:fe"])
s.qa(4, "Automate E22-S07 acceptance tests for the compliance view",
     f"{QA_BASE}; {PW_WEB}. Cases: each measure against seeded data, a 76-day request flagged at "
     f"risk, 403 for other roles, audit `analytics.export`, tenant B returns no data, keyboard, contrast and "
     f"axe checks in English and Hindi. Done when: AC1-AC4 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S08 league tables
s = EPIC.story("S08")
s.t("be", "BE", "BE", 6,
    "Rank branches on a chosen KPI with volumes, targets and groupings",
    f"`{AN}/app/league.py` and `GET /api/v1/analytics/league?kpi=&month=`: branches ranked with "
    f"value, N, target and change from last month, grouped by `branch_groups`; branches below the "
    f"minimum volume listed unranked as Low volume; staff API only (no public route), and a doctor "
    f"dimension is refused with 422 `VALIDATION_ERROR`; exports write audit `analytics.export`; "
    f"another tenant's branches never appear. Done when: AC1-AC4 API paths pass in "
    f"`apps/backend/tests/integration/analytics/test_league.py`.",
    [1, 2, 3, 4], ["E22-S01:be", "E22-S10:be"])
s.t("ui", "FE", "UI", 6,
    "Build the internal branch league table",
    f"`{ANA_UI}/league/page.tsx`: KPI and month pickers, ranked branches with N, target and change, "
    f"Low volume as text, grouping headers, Internal only label, export. Meets {A11Y}. Done when: "
    f"AC1, AC2 and AC4 pass in `apps/web/tests/e2e/analytics-league.spec.ts` with axe-core.",
    [1, 2, 4], [":be", "E22-S02:fe"])
s.qa(4, "Automate E22-S08 acceptance tests for league tables",
     f"{QA_BASE}; {PW_WEB}. Cases: ranking with value, N, target and change by group, Low volume "
     f"unranked, no public route and no doctor ranking, audit `analytics.export`, tenant B branches "
     f"never shown, keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC4 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S09 scheduled exports
s = EPIC.story("S09")
s.t("be", "BE", "BE", 8,
    "Send scheduled export links to active staff only, with retries and run audit",
    f"`{AN}/app/export_schedules.py` and `POST /api/v1/analytics/export-schedules` and `DELETE /api/v1/analytics/export-schedules/{{schedule_id}}` (CA; "
    f"backend LLD 7.3): recipients must be active staff of the same tenant (else 422); the "
    f"`exports.scheduled_run` job sends at the schedule's local time (for example Monday 07:00) an "
    f"email with a link that requires sign-in and no attachment, aggregates only; recipients are "
    f"joined on active accounts, and a deprovisioning event (P3-S07) removes the recipient and tells "
    f"the chain admin; email failures retry 3 times with backoff, then the run is marked failed and "
    f"the chain admin alerted. Audit `export.run` for each run. Done when: AC1-AC4 API paths pass in "
    f"`apps/backend/tests/integration/analytics/test_export_schedules.py` with a fake SES.",
    [1, 2, 3, 4], ["E22-S01:be", "P3-S07", "P4-S07"])
s.t("fe", "FE", "FE", 2,
    "Add export schedule hooks",
    "`apps/web/features/analytics/schedules-api.ts`: list, create with recipient picker limited to "
    "active staff, delete. Done when: AC4 data path is covered by Vitest tests.",
    [4], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the scheduled exports screen",
    f"`{ANA_UI}/exports/page.tsx`: schedule editor (report, frequency, local time), recipients from "
    f"active staff only, run history with failures. Meets {A11Y}. Done when: AC4 passes in "
    f"`apps/web/tests/e2e/analytics-exports.spec.ts` with axe-core.",
    [4], [":fe"])
s.t("sec", "SEC", "SEC", 2,
    "Review scheduled exports for data leaving the product",
    "Review: email carries a sign-in link and no personal data (verifies CTL-42), leavers removed at "
    "once (CTL-11), recipients limited to the tenant's active staff (CTL-15). Done when: the review "
    "note marks these verified for AC1, AC2 and AC4.",
    [1, 2, 4], [":be"])
s.qa(4, "Automate E22-S09 acceptance tests for scheduled exports",
     f"{QA_BASE}; {PW_WEB}. Cases: weekly Monday 07:00 run to 3 active staff with a sign-in link and "
     f"no attachment, deprovisioned recipient removed and chain admin told, SES failure retried 3 "
     f"times then run failed and alert, audit `export.run`, recipients only from the tenant's active "
     f"staff, keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC4 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S10 analytics settings
s = EPIC.story("S10")
s.t("db", "DB", "DB", 3,
    "Create `kpi_targets`, `branch_groups` and `branch_group_members`",
    "Alembic revision in the 0026 group as in data LLD 3.16: RLS T1 with FORCE, "
    "`uq_kpi_targets_scope`, `uq_branch_groups_tenant_id_name`; the suppression threshold is "
    "`clinic_settings.settings_doc` key `analytics.min_cell_count` (3-50, default 5, backend LLD 11.5). "
    "Reversible. Done when: AC1 "
    "storage holds in `apps/backend/tests/integration/analytics/test_analytics_settings_schema.py` "
    "with the tenant B insert refused.",
    [1], ["P2-S04"])
s.t("be", "BE", "BE", 6,
    "Serve analytics settings with plan gate, validation and audit",
    f"`{AN}/app/settings.py` with `GET`/`PUT /api/v1/analytics/settings` (CA; If-Match): KPI targets "
    f"(for example KPI 22 at 30 minutes), branch groupings (12 branches into 3 regions), suppression "
    f"threshold and default export recipients, shown on the next dashboard load; "
    f"`Entitlements.require('F22')` returns 403 `FEATURE_NOT_IN_PLAN` for Hospital plans; audit "
    f"`analytics.settings_update` with before and after; a write for another tenant's branch grouping "
    f"returns 404. Done when: AC1-AC3 API paths pass in "
    f"`apps/backend/tests/integration/analytics/test_analytics_settings.py`.",
    [1, 2, 3], [":db", "P2-S06", "P2-S07"])
s.t("fe", "FE", "FE", 2,
    "Add analytics settings hooks",
    "`apps/web/features/analytics/settings-api.ts`: query and PUT with If-Match and field errors; "
    "FEATURE_NOT_IN_PLAN hides chain analytics. Done when: AC1 and AC2 data paths are covered by "
    "Vitest tests.",
    [1, 2], [":be"])
s.t("ui", "FE", "UI", 6,
    "Build the analytics settings page",
    f"`apps/web/app/(staff)/settings/analytics/page.tsx`: KPI targets, branch groups with member "
    f"picker, suppression threshold, default recipients; hidden for Hospital plans. Meets {A11Y}. "
    f"Done when: AC1-AC3 pass in `apps/web/tests/e2e/analytics-settings.spec.ts` with axe-core.",
    [1, 2, 3], [":fe"])
s.t("doc", "DOC", "BE", 1,
    "Document the analytics tenant settings",
    "Add KPI targets, branch groupings, `analytics.min_cell_count` and export recipients to "
    "`docs/operations/tenant-settings.md` and the endpoints to `docs/api/staff-api.md`. Done when: "
    "AC1 settings are documented.",
    [1], [":be"])
s.qa(4, "Automate E22-S10 acceptance tests for analytics settings",
     f"{QA_BASE}; {PW_WEB}. Cases: KPI 22 target of 30 minutes and 3 regions shown on the next "
     f"load, Hospital plan hidden and 403, audit `analytics.settings_update`, tenant B grouping 404, "
     f"keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC3 are automated and green in CI.",
     [":ui"])

# ---------------------------------------------------------------- S11 embedded BI add-on
s = EPIC.story("S11")
s.t("ops", "OPS", "OPS", 12,
    "Run the embedded BI service privately in ap-south-1 against the analytics replica",
    "Blocked until DECISIONS-FOR-USER item 22 records the BI tool (Superset or Metabase; licence for "
    "embedded use Not verified); the story is not ready before that. Then Terraform for a private ECS "
    "service of the chosen tool in ap-south-1 with no public "
    "ingress, connected as `clinic_analytics_ro` to the replica or primary, secrets in Secrets "
    "Manager, image built and scanned in CI (P7-S01). Done when: AC1 infrastructure is up in staging "
    "with `terraform plan` clean and the service unreachable from the internet.",
    [1], ["E22-S01:ops", "P1-S03", "P7-S01"])
s.t("be", "BE", "BE", 8,
    "Issue server-side, tenant-scoped BI guest tokens for the add-on",
    f"`{AN}/app/embedded_bi.py` and `POST /api/v1/analytics/embed-token`: "
    f"`Entitlements.require('F22.embedded_bi')` returns 403 `FEATURE_NOT_IN_PLAN` without the add-on; "
    f"the backend requests the guest token server-side with the tenant from the session only, from "
    f"the BI tool recorded in DECISIONS-FOR-USER item 22 (Superset RLS clause or Metabase locked "
    f"parameters); any client-supplied tenant parameter is "
    f"rejected and returns no data; tokens live at most 5 minutes; audit `bi.token_issue` with user, "
    f"tenant scope and expiry. Done when: AC1-AC4 API paths pass in "
    f"`apps/backend/tests/integration/analytics/test_embed_token.py`.",
    [1, 2, 3, 4], [":ops"])
s.t("fe", "FE", "FE", 4,
    "Load the BI embed through the BFF within the CSP",
    "`apps/web/features/analytics/embedded-bi.ts`: fetch the guest token from our own API only (the "
    "browser never calls the BI token API), add the BI host to `frame-src` in "
    "`apps/web/next.config.ts` for this route only, refresh before the 5-minute expiry. Done when: AC1 "
    "and AC2 browser paths are covered by Vitest tests.",
    [1, 2], [":be"])
s.t("ui", "FE", "UI", 4,
    "Build the page around the BI embed",
    f"`{ANA_UI}/bi/page.tsx`: page shell, loading and error states, add-on upsell hidden text for "
    f"tenants without it. Meets {A11Y}. Done when: AC4 passes in "
    f"`apps/web/tests/e2e/analytics-bi.spec.ts` with axe-core.",
    [4], [":fe"])
s.t("sec", "SEC", "SEC", 4,
    "Security test of tenant scoping in the embedded BI",
    "Test tampering with the tenant parameter, token reuse after expiry and direct calls to the BI "
    "token API, including the guest-token RLS issues reported for Superset 5.0; verifies CTL-19, "
    "CTL-15 and CTL-22 (CSP). Done when: the test report shows AC1 and AC2 hold with no open high "
    "finding.",
    [1, 2], [":be", ":fe"])
s.t("doc", "DOC", "OPS", 2,
    "Add the BI variables to `.env.example` and the BI runbook",
    "Add the BI service URL and guest-token secret names to the root `.env.example` with placeholders "
    "and a runbook entry in `docs/operations/runbook.md` for the BI service and token failures. Done "
    "when: AC1 configuration is documented.",
    [1], [":ops"])
s.qa(6, "Automate E22-S11 acceptance tests for embedded BI",
     f"{QA_BASE}; {PW_WEB}. Cases: server-side token with tenant scope and the browser never calling "
     f"the BI token API (network assertion), crafted tenant parameter rejected with no other tenant's "
     f"data, 403 without the add-on, audit `bi.token_issue` with expiry at most 5 minutes, page "
     f"keyboard, contrast and axe checks in English and Hindi. Done when: AC1-AC4 are automated and green in CI.",
     [":ui", ":be"])
