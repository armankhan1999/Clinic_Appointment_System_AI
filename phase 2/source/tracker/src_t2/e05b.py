"""E05 SaaS operations console: stories S07-S12."""
from common import (ARCH, BE, COMP, DBA, FEE, INTE, OPSE, UI, SECE, EP, EV, P, T, Story, ref)

PLT = "apps/backend/src/clinic/platform"
ANL = "apps/backend/src/clinic/analytics"
OPS_APP = "apps/ops/app"

# ---------------------------------------------------------------- E05-S07
s = Story("E05-S07", sec="billing ledger integrity and tenant isolation of usage",
          doc="usage-correction and provider-bill endpoints and the reconciliation runbook")
db = s.t("DB", DBA, 6, "Create the append-only usage ledger, the provider rate cards and the hourly roll-up ledger",
    f"Platform revision p003: {T('platform.usage_events')} partitioned by month with `uq_usage_events_tenant_id_idempotency_key_occurred_at`, "
    f"`correction_of`, and a trigger refusing UPDATE and DELETE; idempotency keys derive from the provider message id (`msg:<provider message id>`) "
    f"and `occurred_at` comes from the source event, so every repeat carries the same key and time (AC2). This revision creates "
    f"{T('platform.provider_rate_cards')} (versioned provider rates per meter and category, data LLD 3.2; P6-S07-T01 adds the Vertex AI rates), so "
    f"each event carries the provider cost in integer micros of a rupee and the rate-card version (AC1). {T('platform.usage_rollups')} holds hourly rows on IST hours "
    f"per tenant, facility and meter, and {T('platform.usage_aggregates')} the monthly totals frozen at invoicing; daily totals are a GROUP BY over "
    f"the roll-ups, not a table (AC4). Done when: the revision round-trips and UPDATE or DELETE on a ledger row fails for every role.",
    acs=[1, 2, 3, 4], deps=["P2-S01-T01"], tag="db")
be = s.t("BE", BE, 8, "Record usage from the causing transaction with rate-card cost and a purpose, and correct it only by reversal",
    f"`{PLT}/app/metering.py` `Metering.record_usage(meter, quantity, source_key, branch_id, attributes)`: writes {EV('usage.recorded')} to the "
    f"tenant's {T('outbox_events')} in the caller's transaction (P4-S01-T02); the `metering` queue consumer, idempotent through P4-S01-T04, copies it "
    f"to {T('platform.usage_events')} with the same key, the provider cost in micros from the current {T('platform.provider_rate_cards')} version "
    f"(shown and invoiced in paise) and the message's purpose as a reporting attribute, never a second event or charge, so a delivered utility "
    f"message gives one `meter.whatsapp_message` row with category `utility` and a repeated status leaves one row (AC1, AC2). "
    f"{EP('POST /api/ops/v1/usage/corrections')} writes a reversing row and a new row with a reason; originals are never changed (AC3). Done when: "
    f"AC1-AC3 pass in `apps/backend/tests/integration/platform/test_metering.py` with a delivered WhatsApp utility status from E03-S09's producer.",
    acs=[1, 2, 3], deps=[db, "P4-S01-T02", "P4-S01-T04"], tag="be")
ru = s.t("BE", BE, 6, "Roll usage up every hour on IST hours with a late-event window and canary exclusion",
    f"Job `metering.rollup` hourly (Proposed; backend LLD 8.5): adds the past hour's {T('platform.usage_events')} to {T('platform.usage_rollups')} "
    f"per tenant, facility and meter; daily (IST) and monthly totals are derived from those rows; an event up to 3 days late (Proposed cut-off) is "
    f"added to the row of the hour it occurred in while the month is open (AC4); tenants with `is_canary` are skipped, so billing and KPIs exclude "
    f"them (AC6, P5-S05). Done when: AC4 and AC6 pass in `apps/backend/tests/integration/platform/test_rollup.py` with a controllable clock.",
    acs=[4, 6], deps=[be], tag="rollup")
rc = s.t("BE", BE, 6, "Reconcile ledger totals with monthly provider bills before invoicing",
    f"Job `usage.reconcile_providers` and {EP('POST /api/ops/v1/provider-bills')} (ops upload of Meta, SMS, telephony and Vertex AI bills, one "
    f"parser per provider format): compare per provider account and month; a difference over 0.5% (NFR-COST-1) opens a reconciliation ticket in "
    f"{T('platform.support_tickets')} and blocks `invoices.draft` for that period until resolved; the first live month's result is kept as evidence "
    f"(AC5). Done when: AC5 passes in `apps/backend/tests/integration/platform/test_provider_reconcile.py` with one sample bill in each provider's "
    f"format.", acs=[5], deps=[ru], tag="recon")
s.t("SEC", SECE, 3, "Review ledger immutability and isolation",
    "Check that tenants can read only their usage, that no runtime role can update or delete ledger rows, that corrections need the ops role and a "
    "reason, and that keys cannot collide across meters. Verifies CTL-16, CTL-24 and CTL-57. Done when: findings fixed with tests.",
    acs=[2, 3], deps=[be])
s.t("DOC", OPSE, 2, "Document usage corrections and provider reconciliation",
    "`docs/operations/runbook.md`: correcting usage by reversal, reading a reconciliation ticket; `docs/api/ops-api.md`: correction and provider-bill "
    "endpoints. Done when: documented.", acs=[3, 5], deps=[rc])
s.qa(6, "Automate: AC1 one `meter.whatsapp_message` row with every field (cost in micros, purpose attribute) for a delivered utility "
    "message; AC2 three identical statuses give one row with the same key and time; AC3 reversal plus new row with the original untouched; AC4 "
    "hourly roll-up rows, derived daily (IST) and monthly totals, and a 3-day-late event in its hour; AC5 one sample bill per provider format and a "
    "1% gap that opens a ticket and blocks invoicing; AC6 canary excluded. Done when: all six criteria pass in CI.",
    deps=[rc, ref("E03-S09", "meter")])

# ---------------------------------------------------------------- E05-S08
s = Story("E05-S08", sec="billing data per tenant and the export of usage", doc="usage endpoints and the overage-policy tenant setting")
be = s.t("BE", BE, 6, "Show usage against allowances with projections and alert at 80% and 100% once per month",
    f"{EP('GET /api/v1/tenant/usage', 'GET /api/v1/tenant/usage/export')}: this month's usage per facility and meter, the allowance from the contracted "
    f"price book times facilities, a projected month-end figure and estimated overage in rupees, from the hourly roll-up in {T('platform.usage_rollups')}, with today's counts read from the ledger directly so they appear within 15 minutes (AC1); when a facility "
    f"crosses 80% and then 100% of an allowance the roll-up emails billing contacts and raises a console notice once per threshold per month "
    f"(`alerted_80_at`, `alerted_100_at`) (AC2); the CSV export holds only the tenant's rows with facility, meter, date and quantity (AC4). "
    f"Done when: AC1, AC2 and AC4 pass in `apps/backend/tests/integration/platform/test_usage_view.py`.",
    acs=[1, 2, 4], deps=[ref("E05-S07", "rollup"), ref("E05-S04", "be")], tag="be")
cap = s.t("BE", BE, 4, "Apply the cap or allow-overage policy to AI voice minutes",
    f"Tenant setting `usage.overage_policy` (`cap` or `allow`, Proposed) and `Metering.allowance_state(meter)`; with `cap` at 100% of AI voice minutes "
    f"{EP('POST /internal/v1/calls')} returns forward-to-hospital-number for new calls and the console shows the cap; with `allow` calls continue and "
    f"are billed at the overage rate (AC3). The voice receptionist ships in E11 (R2), so R1 proves the decision at the internal API. Done when: AC3 "
    f"passes for both policies.", acs=[3], deps=[be], tag="cap")
fe = s.t("FE", FEE, 3, "Add usage client with Indian number formatting and CSV download",
    "Queries for usage and export, `en-IN` grouping for amounts and counts from `packages/i18n`. Done when: Vitest covers grouping and export.",
    acs=[4, 5], deps=[cap], tag="fe")
ui = s.t("FE", UI, 6, "Build the usage page with charts, table alternatives and notices",
    "Usage section of `apps/web/app/(staff)/settings/billing/page.tsx`: per facility and meter bars against allowance, projection, estimated overage, "
    "80% and 100% notices, cap state, and a data table for every chart. Done when: AC5 passes keyboard and axe checks with contrast at least 4.5:1.",
    acs=[1, 2, 3, 5], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review usage view and export isolation",
    "Check export and view parameters cannot reach another tenant and that CSV cells are neutralised against formula injection. Verifies CTL-15 and "
    "CTL-21. Done when: findings fixed with tests.", acs=[4], deps=[be])
s.t("DOC", BE, 1, "Document usage endpoints and the overage policy",
    "`docs/api/staff-api.md`: usage and export, alert thresholds, `usage.overage_policy`. Done when: documented.", acs=[2, 3], deps=[cap])
s.qa(6, "Automate: AC1 figures per facility and meter, a new event visible within 15 minutes; AC2 one email and notice per threshold per month; AC3 cap and allow at the internal API; AC4 "
    "own rows only; AC5 Playwright `apps/web/tests/e2e/usage.spec.ts` with table alternatives and axe, plus the manual NVDA and TalkBack pass QA records for the release. Done when: all five criteria pass in CI.",
    deps=[cap, ui])

# ---------------------------------------------------------------- E05-S09
s = Story("E05-S09", sec="money, tax and invoice integrity (ASVS L3 for billing)",
          doc="invoice endpoints, the CA-approved tax rules and the invoice-run runbook")
ca = s.t("DOC", COMP, 3, "Get chartered-accountant sign-off on the invoice tax rules before the build",
    "Record in `docs/compliance/gst-invoicing-rules.md`, signed off by a chartered accountant: place of supply and CGST+SGST versus IGST, the SAC "
    "code (sources differ: 998313-998315 or 998431), per-line rounding to the paisa, invoice numbering format per financial year and series, the "
    "default billing GSTIN for a facility without one, and the e-invoicing threshold and reporting window. All are Not verified in the backlog. "
    "Done when: the signed rules are recorded; any change to AC1-AC4 or AC7 goes back to the product owner.", acs=[1, 2, 3, 4, 7], tag="ca")
adr = s.t("DOC", ARCH, 6, "Close ADR-219: build or buy the invoice engine after a spike",
    "Spike Zoho Billing (India data centre, IRN as a GST Suvidha Provider) against an in-house engine behind an `InvoiceEngine` port, and record the "
    "decision in the HLD ADR-219 entry (backlog note on E05-S09; research recommends buy). Done when: ADR-219 is Decided and the port's interface is "
    "fixed.", acs=[4], tag="adr")
db = s.t("DB", DBA, 6, "Create invoices, lines, gap-free series and credit notes",
    f"Platform revision p003: {T('platform.invoices', 'platform.invoice_lines', 'platform.invoice_series', 'platform.credit_notes')} per data LLD "
    f"3.2: integer paise, status including `pending_irn`, unique number per series and financial year, immutable issued rows (trigger refuses "
    f"updates except IRN and payment fields). Done when: the revision round-trips and an update to an issued amount fails.",
    acs=[2, 5, 7], deps=[ref("E05-S06", "db")], tag="db")
run = s.t("BE", BE, 8, "Rate the month into one invoice per GSTIN with per-facility lines and line-level GST",
    f"`{PLT}/app/invoicing.py` and job `invoices.draft` (1st at 04:00 IST), {EP('POST /api/ops/v1/invoice-runs', 'GET /api/ops/v1/invoice-runs')}: "
    f"one invoice per billing entity with lines per facility (facility-days from `rate_facility_days`, E01-S11) and overage per meter; tax per the "
    f"CA rules: same state as SlotSense's registration gives 9% CGST + 9% SGST, otherwise 18% IGST (AC1); tax computed per line and rounded to the "
    f"paisa, totals equal line sums exactly (AC2); a facility without a GSTIN bills to the default entity and the finance manager is told before "
    f"issue (AC3). Done when: AC1-AC3 pass in `apps/backend/tests/integration/platform/test_invoice_run.py` for the Karnataka and Maharashtra case.",
    acs=[1, 2, 3], deps=[db, ca, ref("E01-S11", "rate"), ref("E05-S07", "rollup"), ref("E05-S05", "be")], tag="run")
iss = s.t("BE", BE, 6, "Issue invoices with consecutive numbers, PDFs and credit notes only",
    f"{EP('POST /api/ops/v1/invoices/{invoice_id}/issue', 'POST /api/ops/v1/invoices/{invoice_id}/credit-notes')}: numbering takes the next value of "
    f"{T('platform.invoice_series')} under a row lock in the issuing transaction, so numbers are unique and consecutive per financial year and "
    f"series, and every issue is audited (AC7); issued invoices are never edited and errors are corrected by a credit note referencing the original "
    f"(AC5); the PDF is rendered on the `render` queue to S3. Emits {EV('invoice.issued')}. Done when: AC5 and AC7 pass in "
    f"`apps/backend/tests/integration/platform/test_invoice_issue.py` including 20 concurrent issues with no gap.",
    acs=[5, 7], deps=[run, adr], tag="issue")
irn = s.t("INT", INTE, 6, "Register e-invoices with the IRP before sending, with retries and a 24-hour alert",
    f"An `IrpClient` behind the ADR-219 port (direct GSP or Zoho Billing): when e-invoicing is on, obtain the IRN and signed QR before the invoice is "
    f"sent; if the IRP is unreachable the invoice stays `pending_irn` and is retried with jittered backoff, alerting SlotSense operations if not "
    f"registered within 24 hours (AC4). Done when: AC4 passes against the IRP sandbox or the invoicing provider's sandbox; until that access exists (Not verified), the `pending_irn` retry path is proven against a stub that refuses every call.",
    acs=[4], deps=[iss, adr], tag="irn")
ten = s.t("BE", BE, 3, "Let the finance manager download own invoices with the usage breakdown",
    f"{EP('GET /api/v1/tenant/invoices', 'GET /api/v1/tenant/invoices/{invoice_id}/document')}: PDF by short presigned URL and usage lines; other "
    f"tenants' invoices are never listed and their ids return 404 (AC6). Done when: AC6 passes in the P2-S10 suite.", acs=[6], deps=[iss], tag="ten")
fe = s.t("FE", FEE, 3, "Add invoice client for the ops and staff consoles",
    "Queries for runs, invoices, credit notes and documents; no optimistic updates on money. Done when: Vitest covers the issue flow states.",
    acs=[5, 6], deps=[ten, irn], tag="fe")
ui = s.t("FE", UI, 6, "Build invoice runs and invoice detail in ops and the invoice list for tenants",
    f"`{OPS_APP}/invoices/page.tsx` and `{OPS_APP}/invoices/[id]/page.tsx` (lines per facility, taxes, IRN state, credit notes); staff invoices list on "
    f"`apps/web/app/(staff)/settings/billing/page.tsx`. Done when: renders and passes axe.", acs=[1, 4, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 4, "Review invoicing for numbering, immutability and money integrity",
    "Race the issue endpoint, attempt edits of issued invoices through every path, check paise arithmetic and rounding, and isolation of the tenant "
    "invoice endpoints. Verifies CTL-24, CTL-15 and CTL-57 at ASVS Level 3. Done when: findings fixed with tests.",
    acs=[2, 5, 6, 7], deps=[irn])
s.t("DOC", OPSE, 2, "Document invoice runs and add the monthly invoicing runbook",
    "`docs/api/ops-api.md` endpoints; `docs/operations/runbook.md` monthly run, `pending_irn` handling and credit notes. Done when: documented.",
    acs=[4, 5], deps=[irn])
s.qa(8, "Automate: AC1 two invoices with CGST+SGST and IGST; AC2 per-line rounding and exact totals; AC3 default GSTIN and notice; AC4 IRN before "
    "send and `pending_irn` with alert (a refusing stub until sandbox access exists); AC5 credit note only; AC6 own invoices and PDF; AC7 consecutive numbers under concurrency and audit. Done "
    "when: all seven criteria pass in CI.", deps=[ten, irn, ui])

# ---------------------------------------------------------------- E05-S10
s = Story("E05-S10", sec="money collection, write-offs and our own payment webhook",
          doc="collections endpoints and the collections and TDS runbook")
ca = s.t("DOC", COMP, 2, "Get chartered-accountant sign-off on the TDS rules before the build",
    "Record in `docs/compliance/tds-rules.md`: the TDS rate (2% or 10%), the Income-tax Act 2025 section mapping, and whether TDS applies to the GST "
    "component, all Not verified in the backlog. Done when: signed off; if the rate differs from the 2% example, AC2's example is updated by the "
    "product owner.", acs=[2], tag="ca")
db = s.t("DB", DBA, 4, "Create invoice payments and TDS receivables",
    f"Platform revision p003: {T('platform.invoice_payments', 'platform.tds_receivables')} per data LLD 3.2 (match status, write-off with approver, "
    f"TDS review date); dunning and dispute fields on {T('platform.invoices')}. Done when: the revision round-trips.",
    acs=[1, 2, 5, 6], deps=[ref("E05-S09", "db")], tag="db")
mt = s.t("BE", BE, 8, "Import bank statements, match payments to invoices and track TDS short payments",
    f"`{PLT}/app/collections.py`: {EP('POST /api/ops/v1/bank-statements', 'POST /api/ops/v1/invoices/{invoice_id}/payments')}: lines match an invoice "
    f"by reference and amount, unmatched lines wait in a review queue (AC1); a ₹1,16,000 payment against ₹1,18,000 with a TDS note records ₹2,000 as "
    f"a TDS receivable tracked until it appears in Form 26AS, going to finance review if not matched in 90 days (Proposed) (AC2). Every payment is "
    f"audited (AC6). Done when: AC1 and AC2 pass in `apps/backend/tests/integration/platform/test_collections.py`.",
    acs=[1, 2, 6], deps=[db, ca], tag="match")
dn = s.t("BE", BE, 6, "Chase overdue invoices on a schedule, pause for disputes and control write-offs",
    f"Daily dunning job: reminders at 1, 7, 15, 30 and 45 days past due (Proposed) to billing contacts, an account-owner call task at 30 days, and "
    f"at 45 days a suspension proposal that needs a second ops approval through E05-S05 (AC3); a logged dispute pauses dunning for that invoice and is "
    f"tracked to resolution (AC5); write-offs above ₹10,000 (Proposed) need the finance lead's approval and every write-off and proposal is audited "
    f"(AC6). Done when: AC3, AC5 and AC6 pass with a controllable clock.", acs=[3, 5, 6], deps=[mt, ref("E05-S05", "be")], tag="dun")
md = s.t("INT", INTE, 6, "Handle failed card or UPI Autopay mandate charges from SlotSense's own Razorpay account",
    f"Webhook {EP('POST /v1/billing/razorpay')} on the gateway for SlotSense's own Razorpay Subscriptions account (signature `X-Razorpay-Signature`, "
    f"dedupe on `x-razorpay-event-id`, answer within 5 s): a failed mandate charge emails the customer a payment link and enters the dunning flow, "
    f"with no service change before the 45-day step (AC4). Not verified: Razorpay's mandate retry schedule. Done when: AC4 passes with signed sandbox "
    f"events.", acs=[4], deps=[dn, "P4-S04-T02"], tag="mandate")
fe = s.t("FE", FEE, 3, "Add collections client in the ops console",
    "Queries and mutations for statements, matches, TDS receivables, disputes and write-offs with approvals. Done when: Vitest covers approval states.",
    acs=[1, 6], deps=[md], tag="fe")
ui = s.t("FE", UI, 6, "Build the collections view: review queue, TDS receivables, dunning and disputes",
    f"Collections tab in `{OPS_APP}/invoices/page.tsx`: unmatched lines to match by hand, TDS receivables with review dates, dunning stage per "
    f"invoice, dispute log, write-off approval. Done when: renders and passes axe.", acs=[1, 2, 3, 5, 6], deps=[fe], tag="ui")
s.t("SEC", SECE, 4, "Review collections for payment integrity and webhook security",
    "Check webhook signature and replay handling, approval separation for write-offs and suspensions, and that statement imports cannot alter "
    "issued invoices. Verifies CTL-28, CTL-29, CTL-14 and CTL-24. Done when: findings fixed with tests.", acs=[4, 6], deps=[md])
s.t("DOC", OPSE, 2, "Add collections, dunning and TDS tracking to the runbook",
    "`docs/operations/runbook.md` steps and `docs/api/ops-api.md` endpoints. Done when: documented.", acs=[1, 2, 3], deps=[md])
s.qa(8, "Automate: AC1 match and review queue; AC2 ₹2,000 TDS receivable and 90-day review; AC3 reminder schedule and second approval at 45 days; "
    "AC4 failed mandate gives a payment link and joins dunning; AC5 dispute pauses dunning; AC6 audit and write-off approval above ₹10,000. Done "
    "when: all six criteria pass in CI.", deps=[md, ui])

# ---------------------------------------------------------------- E05-S11
s = Story("E05-S11", sec="support access through break-glass and attachments that may hold personal data",
          doc="support ticket endpoints and the support runbook")
db = s.t("DB", DBA, 3, "Create support tickets and ticket events",
    f"Platform revision p003: {T('platform.support_tickets', 'platform.support_ticket_events')} per data LLD 3.2 (encrypted body, severity, "
    f"respond_by, resolve_by), RLS T2 tenant_read plus ops_all. Added although the story lists no DB layer. Done when: the revision round-trips and a "
    f"tenant role reads only its tickets.", acs=[1, 6], deps=["P2-S01-T01"], tag="db")
be = s.t("BE", BE, 8, "Raise tickets with severity clocks, breach alerts, scanned attachments and break-glass by ticket",
    f"`{PLT}/app/support.py`: {EP('POST /api/v1/support/tickets', 'GET /api/v1/support/tickets', 'GET /api/ops/v1/support/tickets', 'POST /api/ops/v1/support/tickets/{ticket_id}/messages')}: "
    f"response and resolution clocks start from the severity targets (Sev 1 24x7; Sev 2-4 on working days, Proposed) and are shown to both sides "
    f"(AC1); a missed response target alerts the support lead through a {T('scheduled_jobs')} timer and counts in the monthly SLA report (AC3); "
    f"tenant access by a support engineer is only a P3-S08 grant carrying the ticket id (AC4); attachments are malware-scanned and text that looks "
    f"like personal data (Presidio analyzer) triggers a warning to remove it (AC5); a hospital IT admin lists only its tenant's tickets (AC6). "
    f"Done when: AC1 and AC3-AC6 pass in `apps/backend/tests/integration/platform/test_support.py`.",
    acs=[1, 3, 4, 5, 6], deps=[db, "P3-S08-T04"], tag="be")
ops = s.t("OPS", OPSE, 4, "Page on-call for Sev 1 tickets and open incidents when patient channels are affected",
    "Sev 1 creation publishes to the P5-S04 on-call route with the ticket id; when the ticket marks patient channels affected, an incident is opened "
    "under P5-S06; monthly SLA report data from ticket clocks. Terraform in `infrastructure/terraform/modules/observability/`. Done when: AC2 passes "
    "in staging with a test page.", acs=[2], deps=[be, "P5-S04-T03", "P5-S06-T02"], tag="ops")
fe = s.t("FE", FEE, 3, "Add support ticket client for the staff and ops consoles",
    "Clients with presigned attachment upload and the personal-data warning response. Done when: Vitest covers upload and warning states.",
    acs=[5], deps=[be], tag="fe")
ui = s.t("FE", UI, 8, "Build the ticket form and list for hospitals and the support desk for our team",
    f"`apps/web/app/(staff)/support/page.tsx` (form with severity, clocks, list) and `{OPS_APP}/support/page.tsx`, `{OPS_APP}/support/[ticketId]/page.tsx`. "
    f"Every field labelled, errors announced, contrast at least 4.5:1. Done when: AC7 passes keyboard and axe checks.",
    acs=[1, 7], deps=[fe], tag="ui")
s.t("SEC", SECE, 3, "Review support tickets for data exposure and access paths",
    "Check attachment scanning, that ticket bodies are encrypted and kept out of logs, and that no support path reaches tenant data without a grant. "
    "Verifies CTL-14, CTL-55 and CTL-67. Done when: findings fixed with tests.", acs=[4, 5, 6], deps=[be])
s.t("DOC", OPSE, 2, "Write the support process and severity targets into the runbook",
    "`docs/operations/runbook.md`: severities and targets (Proposed except Sev 1 resolution), paging, break-glass by ticket; `docs/api/ops-api.md` "
    "endpoints. Done when: documented.", acs=[1, 2, 4], deps=[ops])
s.qa(6, "Automate: AC1 clocks per severity; AC2 Sev 1 pages and opens an incident; AC3 breach alert and SLA count; AC4 access only by grant with "
    "ticket id; AC5 scan and warning; AC6 own tickets; AC7 Playwright `apps/web/tests/e2e/support.spec.ts` with axe, plus the manual NVDA and TalkBack pass QA records for the release. Done when: all seven criteria "
    "pass in CI.", deps=[ops, ui])

# ---------------------------------------------------------------- E05-S12
s = Story("E05-S12", sec="financial reporting restricted to the ops finance role", doc="business-metric definitions and endpoints")
db = s.t("DB", DBA, 4, "Store cost allocations and monthly recurring-revenue snapshots",
    f"Platform revision: {T('platform.cost_allocations')} per data LLD 3.2 and {T('platform.mrr_snapshots')} (tenant, plan, month, MRR, expansion, "
    f"contraction, churn in paise; not in data LLD, needed for cohort retention). Done when: the revision round-trips.",
    acs=[3, 4], deps=[ref("E05-S05", "db"), ref("E05-S09", "db")], tag="db")
mr = s.t("BE", BE, 8, "Compute MRR, ARR, NRR and GRR on agreed definitions, excluding the canary",
    f"`{ANL}/app/business_metrics.py` and monthly snapshot job: MRR is monthly-normalised subscription value excluding taxes, free plans and usage, "
    f"with usage revenue shown separately (AC1); ARR excludes onboarding fees (AC2); NRR and GRR by start-month cohort give 110% and 95% for AC3's "
    f"cohort; {EP('GET /api/ops/v1/business/metrics')} needs the ops finance role (403 otherwise) and every figure excludes the canary tenant (AC6). "
    f"Done when: AC1-AC3 and AC6 pass in `apps/backend/tests/integration/analytics/test_business_metrics.py`.",
    acs=[1, 2, 3, 6], deps=[db, ref("E05-S07", "rollup")], tag="mrr")
gm = s.t("BE", BE, 6, "Compute gross margin per tenant and plan and CAC payback against the 18-month target",
    f"Gross margin from invoiced revenue minus metered and allocated costs in {T('platform.cost_allocations')}, per tenant and plan, flagging tenants "
    f"under 40% (Proposed) (AC4); CAC payback in months as CAC divided by gross-margin-adjusted new MRR, shown against the 18-month target, from "
    f"quarterly costs entered through {EP('POST /api/ops/v1/business/costs')} (AC5). Done when: AC4 and AC5 pass with fixture costs.",
    acs=[4, 5], deps=[mr], tag="gm")
fe = s.t("FE", FEE, 2, "Add business-metrics client in the ops console",
    "Queries and the cost-entry mutation; 403 state. Done when: Vitest covers the 403 state.", acs=[6], deps=[gm], tag="fe")
ui = s.t("FE", UI, 6, "Build the business KPI page with definitions shown beside each figure",
    f"`{OPS_APP}/business/page.tsx`: MRR, usage revenue, ARR, NRR and GRR by cohort, gross margin with flags, CAC payback against target, each with "
    f"its definition and a table alternative. Done when: renders and passes axe.", acs=[1, 3, 4, 5], deps=[fe], tag="ui")
s.t("SEC", SECE, 2, "Review access to business metrics and cost entry",
    "Check role enforcement on metrics and cost entry and that no tenant-facing endpoint exposes margin or other tenants' revenue. Verifies CTL-14 "
    "and CTL-15. Done when: findings fixed with tests.", acs=[6], deps=[gm])
s.t("DOC", BE, 2, "Document the business-metric definitions",
    "`docs/operations/business-metrics.md`: MRR (Stripe definition), ARR, NRR, GRR, gross margin and CAC payback with sources; `docs/api/ops-api.md` "
    "endpoints. Done when: documented.", acs=[1, 2, 3, 4, 5], deps=[gm])
s.qa(6, "Automate: AC1 MRR exclusions and separate usage revenue; AC2 onboarding fees excluded from ARR; AC3 110% NRR and 95% GRR; AC4 margin per "
    "tenant and plan with flags; AC5 CAC payback in months; AC6 403 for other roles and canary excluded. Done when: all six criteria pass in CI.",
    deps=[gm, ui])
