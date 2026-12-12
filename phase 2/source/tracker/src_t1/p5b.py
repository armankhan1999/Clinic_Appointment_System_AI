"""P5 Observability, SLOs and operations: stories S05-S08."""

from common import BE_AGENT, OPS_AGENT, UI, qa, story, t

story(
    "P5-S05",
    t("OPS", "Probe the login page, readiness, patient app and a signed test webhook every minute from two locations",
      "CloudWatch Synthetics canaries in two locations outside our VPC (for example `ap-south-1` and `ap-south-2`) every minute: staff "
      "login page, `/readyz`, the patient web app and a signed test webhook to the gateway (a dedicated test channel route that writes "
      "nothing about a sender); results stored per component; an alarm when 2 consecutive runs fail from both locations. Done when: "
      "P5-S05-AC1 holds.",
      8, acs=[1], deps=["P1-S04-T01"]),
    t("OPS", "Run the canary tenant journey every 15 minutes and page on a failed step",
      "A canary script that signs in as the canary tenant's service user, books and cancels with test doctors through the staff API, "
      "records each step's latency as a metric, and pages on-call when a step fails. Done when: P5-S05-AC2 holds.",
      8, acs=[2], deps=["T01", "T03"]),
    t("BE", "Mark the canary tenant and exclude it from usage, invoices and KPIs",
      "A canary flag on the tenant catalog (`platform.tenants.is_canary`, not yet in the data LLD; name to confirm), set at creation, "
      "honoured by metering, rating and KPI roll-up queries so the canary tenant never appears in usage, invoices or business KPIs. Done "
      "when: P5-S05-AC3 passes.",
      3, acs=[3], deps=["P2-S01-T02"]),
    t("OPS", "Compute monthly availability per component from synthetic results",
      "Monthly computation from the canary results per component feeding the SLA report and the status page data (P5-S08). Done when: "
      "P5-S05-AC4 holds.",
      4, acs=[4], deps=["T01"]),
    qa("Automate the synthetic-check acceptance tests",
       "`infrastructure/tests/test_synthetics.py` in staging: both locations probe the four targets every minute and a forced failure in "
       "both for two runs raises the alarm (AC1); the canary journey records step latencies and a forced booking failure pages (AC2); "
       "`apps/backend/tests/integration/test_canary_exclusion.py` asserts the canary tenant is absent from usage, invoices and KPI "
       "outputs (AC3); the monthly computation matches a fixture of synthetic results (AC4). Done when: all pass.",
       6, deps=["T02", "T04"]),
)

story(
    "P5-S06",
    t("DOC", "Write the incident process with the severity matrix and commander role",
      "`docs/operations/incident-response.md`: Sev 1-4 definitions as in P5-S06-AC1, the incident commander role, opening a channel, the "
      "status-page update rule (within 10 minutes and every 30 minutes for Sev 1, against a 4-hour resolution target, NFR-AVAIL-3) and "
      "blameless reviews within 5 working days. Done when: reviewed by the engineering lead (P5-S06-AC1, AC2, AC4).",
      4, acs=[1, 2, 4], agent=OPS_AGENT),
    t("BE", "Record incidents with severity, commander and clock, and remind status updates",
      "Ops incident endpoints `POST /api/ops/v1/status/incidents` and `PATCH .../{incident_id}` (backend LLD 7.5) extended with severity, "
      "commander, channel link and declared time; for Sev 1 a timer (`scheduled_jobs`) reminds the commander when no status update has "
      "been published within 10 minutes and then every 30 minutes until resolved. Done when: P5-S06-AC1 and AC2 pass.",
      8, acs=[1, 2], deps=["P4-S08-T02", "P2-S01-T02"]),
    t("BE", "Flag an incident as a possible breach and start the CERT-In clock from the time noticed",
      "A 'possible breach' action on the incident records the time noticed and emits `incident.possible_breach_flagged` with that time; "
      "the breach console (E02-S08, R1) consumes it to open the breach record with the 6-hour clock. Until E02-S08 ships, the event and "
      "time are recorded on the incident and in `platform.security_incidents`. Done when: P5-S06-AC3 holds up to the event (the breach "
      "record itself is tested in E02-S08).",
      3, acs=[3], deps=["T02"]),
    t("OPS", "Track review actions with owners and due dates",
      "On resolution, create the review document from a template and open one tracked issue per action with an owner and due date; a "
      "scheduled check flags incidents without a review 5 working days after resolution. Done when: P5-S06-AC4 holds.",
      3, acs=[4], deps=["T02"]),
    qa("Automate the incident process acceptance tests",
       "`apps/backend/tests/integration/test_incidents.py` and `apps/ops/tests/e2e/incidents.spec.ts`: declaring an incident sets "
       "severity, commander, channel and clock (AC1); a Sev 1 without an update for 10 minutes, then 30 minutes, triggers reminders "
       "(AC2); flagging a possible breach emits the event with the time noticed (AC3); the review check flags a missing review after 5 "
       "working days and actions have owners and dates (AC4). Done when: all pass.",
       6, deps=["T03", "T04"]),
)

story(
    "P5-S07",
    t("OPS", "Export audit and security logs daily to Object Lock with a hash manifest and catch-up",
      "Daily export (CloudWatch Logs export task or Firehose) of the previous day's audit and security log groups to an S3 bucket in the "
      "log-archive account with Object Lock compliance mode for 365 days, plus a manifest of object SHA-256 hashes; a failed run alerts "
      "at once and the next run catches up every missing day. Done when: P5-S07-AC1 and AC3 hold.",
      8, acs=[1, 3], deps=["P1-S01-T02", "P5-S02-T03"]),
    t("OPS", "Refuse deletion or shortened retention of archived logs for everyone",
      "Bucket in compliance mode with a default retention of 365 days; bucket policy and SCP deny `PutObjectRetention` reductions and "
      "deletes for all principals including admins. Done when: P5-S07-AC2 holds.",
      2, acs=[2], deps=["T01"]),
    t("OPS", "Retrieve one tenant's log entries for a date with an audited export",
      "`scripts/logs/export_tenant.py` run through the audited log-reader role: reads the archive for the requested date, filters to "
      "entries whose `tenant_id` matches, writes the export, and records the retrieval (who, tenant, date) in the platform audit log. "
      "Done when: P5-S07-AC4 holds.",
      4, acs=[4], deps=["T01"]),
    t("SEC", "Review the log archive for retention, integrity and residency",
      "Verifies CTL-58 (security logging, retention and time, including CERT-In 180 days and DPDP one year) and CTL-57 (tamper "
      "evidence). Done when: findings closed (P5-S07-AC1, AC2).",
      2, acs=[1, 2], deps=["T02"]),
    t("DOC", "Write the runbook for retrieving archived logs for a hospital auditor",
      "`docs/operations/runbooks/log-retrieval.md`: request intake, the audited retrieval script, tenant filtering and delivery. Done "
      "when: reviewed by the security lead (P5-S07-AC4).",
      1, acs=[4], deps=["T03"], agent=OPS_AGENT),
    qa("Automate the log archive acceptance tests",
       "`infrastructure/tests/test_log_archive.py`: yesterday's objects exist with Object Lock for 365 days and match the manifest hashes "
       "(AC1); delete and retention-reduction attempts by an admin role fail (AC2); a forced export failure alerts and the next run "
       "catches up (AC3); a tenant export contains only that tenant's entries and the retrieval is audited (AC4). Done when: all pass.",
       4, deps=["T03", "T04"]),
)

story(
    "P5-S08",
    t("BE", "Publish status data with 90-day history and monthly uptime, checked for personal data",
      "Status publisher in `apps/backend/src/clinic/platform/app/status.py`: component status (messaging, AI voice, staff console, "
      "patient web app, integrations, payments) and incidents from the ops status endpoints, monthly uptime against 99.9% from the "
      "synthetic results (P5-S05), written as `status.json` and an Atom feed; a pre-publish check refuses text with personal-data "
      "patterns or tenant names (ADR-228). Done when: P5-S08-AC1 and AC2 pass.",
      8, acs=[1, 2], deps=["P5-S05-T04", "P5-S06-T02"]),
    t("BE", "Show each hospital the incidents that affected it",
      "`GET /api/v1/tenant/status` (backend LLD 7.3): platform component status plus incidents linked to the caller's tenant with start, "
      "end and impact. Done when: P5-S08-AC3 passes.",
      3, acs=[3], deps=["T01"]),
    t("BE", "Email incident updates to subscribed contacts within 5 minutes with one-click unsubscribe",
      "`platform.status_page_subscribers` (double opt-in, unsubscribe token hash): each published update is emailed within 5 minutes "
      "through SES; the unsubscribe link works in one click without sign-in. Done when: P5-S08-AC4 passes.",
      6, acs=[4], deps=["T01"]),
    t("OPS", "Host the status page outside the main stack",
      "Static hosting of the status page and `status.json` in a bucket and distribution that do not depend on the `ap-south-1` stack "
      "(Proposed: a bucket in another Region behind its own CloudFront distribution, or a provider listed in the sub-processor register). "
      "Done when: with the main stack's origin unavailable the page is still served (P5-S08-AC5).",
      4, acs=[5], deps=["T01"]),
    t("FE", "Design the public status page",
      "`apps/site` `/status` page reading `status.json` (frontend LLD 12.7): component status in text as well as colour, 90-day history, "
      "monthly uptime against the 99.9% target, incident history, contrast at least 4.5:1; no personal data or tenant names. Done when: "
      "the automated part of P5-S08-AC6 (text status, keyboard, contrast, axe) passes in CI (P5-S08-AC1, AC6).",
      6, acs=[1, 6], deps=["T01"], agent=UI),
    t("FE", "Design the 'Service status' view in the staff console",
      "`apps/web` route `/service-status` (RENAMES.md) showing platform status and the tenant's own incidents with "
      "start, end and impact. Done when: axe passes (P5-S08-AC3).",
      4, acs=[3], deps=["T02"], agent=UI),
    t("SEC", "Review the status page for personal data and tenant names",
      "Verifies CTL-42 (residency and data minimisation) and ADR-228: the public page, feed and emails carry no personal data or tenant "
      "names; subscriber emails are protected. Done when: findings closed (P5-S08-AC2).",
      2, acs=[2], deps=["T01"]),
    t("DOC", "Document the tenant status endpoint and status-page subscriptions",
      "Add `GET /api/v1/tenant/status` to `docs/api/staff-api.md` and a hospital-facing note on subscribing to and leaving status emails. "
      "Done when: reviewed (P5-S08-AC3, AC4).",
      1, acs=[3, 4], deps=["T03"], agent=BE_AGENT),
    qa("Automate the status page acceptance tests",
       "`apps/site/tests/e2e/status.spec.ts`, `apps/web/tests/e2e/service-status.spec.ts` and backend tests: the page shows current "
       "status, 90-day history and monthly uptime from synthetic data (AC1); a scanner over the page and feeds finds no personal data or "
       "tenant names (AC2); a hospital admin sees only incidents affecting their tenant (AC3); a subscriber receives an update within 5 "
       "minutes and unsubscribes in one click (AC4); with the main origin blocked the page still loads (AC5); text status, keyboard, "
       "contrast and axe in CI, plus the manual NVDA and TalkBack pass recorded for each release (AC6). Done when: all pass and the "
       "manual pass is recorded.",
       8, deps=["T03", "T04", "T05", "T06", "T07"]),
)
