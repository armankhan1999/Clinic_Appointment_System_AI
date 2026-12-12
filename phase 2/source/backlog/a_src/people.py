"""Personas (design brief section 9) and the non-functional backlog for part a."""


def persona(name: str, who: str, needs: str, channels: str) -> dict:
    return {"name": name, "who": who, "needs": needs, "channels": channels}


PERSONAS = [
    persona(
        "Patient",
        "A person booking or attending an OPD visit, often on a shared family phone, writing in English, Hindi or a regional language.",
        "Book, change or cancel in minutes, know how long the wait is, receive prescriptions and reports safely, and reach a person when needed.",
        "WhatsApp, SMS, AI voice on the hospital's phone number, the hospital website widget and web chat, the patient web app, Telegram",
    ),
    persona(
        "Caregiver (account holder booking for family)",
        "The adult whose phone number is the account holder for children, parents or other dependants (ABDM allows up to six ABHA numbers per mobile).",
        "Pick 'who is this for?' without mix-ups, receive the family's reminders, and give or withdraw consent for dependants.",
        "WhatsApp, phone (AI voice), patient web app",
    ),
    persona(
        "Front-desk executive",
        "Reception staff at a branch who handle walk-ins, phone bookings and the day's schedule.",
        "One screen for today's appointments and alerts, fast booking with two identifiers, and only their own branch's work.",
        "Staff console (`apps/web`) on desktop or tablet",
    ),
    persona(
        "Registration desk",
        "Staff who create or verify the hospital ID (UHID) and ABHA when a patient arrives.",
        "Tokens pre-filled from the booking, Scan & Share check-in, and a duplicate warning before a new record is created.",
        "Staff console; counter QR code",
    ),
    persona(
        "Call-centre agent",
        "A central or branch agent who answers calls, chats and enquiries for one or many branches.",
        "The earliest slot across branches, the patient's context on every transfer, and simple dispositions.",
        "Staff console contact-centre desk; softphone",
    ),
    persona(
        "Call-centre supervisor",
        "The lead of a team of call-centre agents.",
        "Live queues and response timers, call monitoring, and AI-drafted quality scores to confirm or correct.",
        "Staff console",
    ),
    persona(
        "Doctor",
        "A consultant running OPD sessions at one or more branches.",
        "Their own schedule and queue, a 'call next' button, a fast prescription pad, and leave that does not cause chaos.",
        "Staff console on desktop or tablet; WhatsApp alerts",
    ),
    persona(
        "Nurse",
        "A ward or OPD nurse who reviews follow-up check-ins and warning signs.",
        "A queue of flagged check-ins with response targets and the patient's context.",
        "Staff console",
    ),
    persona(
        "Lab and radiology staff",
        "Staff who release laboratory and imaging reports.",
        "'Report ready' alerts sent safely, sensitive results held for the doctor, and family access only with the patient's approval.",
        "Staff console; HIS or LIS",
    ),
    persona(
        "Cashier",
        "Counter staff who collect payments and issue refunds.",
        "A dynamic UPI QR code, payment status confirmed only by the gateway, and refunds to the original method.",
        "Staff console",
    ),
    persona(
        "Finance manager",
        "The hospital's finance lead who pays SlotSense AI and reconciles patient collections.",
        "Correct GST invoices per facility GSTIN, usage that matches the invoice, TDS reconciliation and daily gateway reconciliation.",
        "Staff console (billing and usage); email",
    ),
    persona(
        "TPA desk executive",
        "Staff who handle cashless insurance pre-authorisation and discharge.",
        "Complete documents before submission, timestamps that prove the IRDAI clock, and status updates sent to families.",
        "Staff console",
    ),
    persona(
        "Quality and NABH coordinator",
        "The owner of accreditation evidence: SOPs, complaints, KPIs and audits.",
        "KPI 22 measured exactly, complaint registers, controlled documents and audit exports that hold up in an assessment.",
        "Staff console; scheduled exports",
    ),
    persona(
        "Data protection officer (DPO)",
        "The hospital's privacy lead under the DPDP Act; the hospital is the data fiduciary and SlotSense AI its processor.",
        "Consent evidence, rights requests answered on time, breach clocks, tamper-evident audit exports and processor contracts.",
        "Staff console privacy centre; email and SMS alerts",
    ),
    persona(
        "Branch admin",
        "The person who configures and runs one branch.",
        "Rosters, leave, departments, staff roles and branch settings, without calling a vendor.",
        "Staff console admin",
    ),
    persona(
        "Chain admin",
        "The person who configures and controls access for all branches of a hospital chain.",
        "Branches, single sign-on, roles across branches, central price lists, plan switches, usage and branding.",
        "Staff console admin",
    ),
    persona(
        "Chain leadership (COO, CFO)",
        "Executives who compare branches and pay for the platform.",
        "Branch league tables, NABH KPI 22, revenue by booking channel and a predictable SlotSense AI bill.",
        "Staff console analytics; scheduled exports",
    ),
    persona(
        "Hospital IT and integration admin",
        "The hospital's IT owner for the HIS, single sign-on and security reviews.",
        "Connector health, SSO setup, security evidence (VAPT letter, DPA, sub-processors), audit logs and support with clear targets.",
        "Staff console admin; email; status page",
    ),
    persona(
        "SlotSense operations (support and billing)",
        "Our team who run support tickets, subscriptions, invoices and collections.",
        "One console for tenants, plans, usage, invoices and tickets with timers, without seeing patient data by default.",
        "Ops console (`apps/ops`), IP-restricted",
    ),
    persona(
        "SlotSense implementation engineer",
        "Our engineer who onboards a hospital: data imports, connectors, WhatsApp numbers and go-live.",
        "A guided checklist, validated imports, a sandbox tenant and branch-by-branch go-live.",
        "Ops console; the hospital's staff console through a time-boxed, audited grant",
    ),
    persona(
        "Platform operator (SlotSense engineer with audited break-glass access)",
        "Our engineer who builds and runs the platform: cloud accounts, pipelines, databases, observability and on-call.",
        "Infrastructure as code, safe deploys, good telemetry, and break-glass access to a tenant that is approved, time-boxed and visible to that tenant.",
        "AWS accounts, GitHub, ops console, on-call paging",
    ),
]


def nfr(nid: str, requirement: str, target: str, verify: str, source: str) -> dict:
    area = nid.split("-")[1]
    return {
        "id": nid,
        "area": area,
        "requirement": requirement,
        "target": target,
        "verify": verify,
        "source": source,
    }


NFRS = [
    # Performance
    nfr(
        "NFR-PERF-1",
        "Staff API read endpoints respond quickly under normal load, excluding time spent waiting on external providers.",
        "p95 < 300 ms server time with 20 active tenants and 50 concurrent staff users per tenant (load profile Proposed)",
        "Load test in staging before each release; server-side latency histograms from OpenTelemetry; the release is blocked if p95 is 300 ms or more",
        "Design brief section 7; load profile Proposed",
    ),
    nfr(
        "NFR-PERF-2",
        "Staff API write endpoints respond quickly, excluding external calls.",
        "p95 < 600 ms server time under the NFR-PERF-1 load profile",
        "Same load test and histograms as NFR-PERF-1",
        "Design brief section 7",
    ),
    nfr(
        "NFR-PERF-3",
        "Patients get a chat reply quickly, measured from receipt of the inbound message at the gateway to the outbound send request.",
        "p95 < 5 s (Phase 1 measured p95 20.34 s, `docs/architecture/hld-lld.md:252-254`)",
        "Trace spans from gateway to send over the eval suites at production settings and over live traffic; weekly report per tenant",
        "BRD F10 (5-second target)",
    ),
    nfr(
        "NFR-PERF-4",
        "AI voice replies feel conversational on a phone call.",
        "About 1.5 s from the end of the caller's speech to the start of the agent's audio at p50; p95 <= 2.5 s (p95 Proposed)",
        "Pilot measurement from call timestamps over at least 200 calls",
        "BRD F11 (about 1.5 s, measured in the pilot); p95 Proposed",
    ),
    nfr(
        "NFR-PERF-5",
        "Inbound webhooks are acknowledged fast enough that providers do not retry or time out; ABDM Scan & Share is answered inside ABDM's window.",
        "p99 < 2 s from receipt to HTTP 2xx; Scan & Share answered within ABDM's 30-second window",
        "Gateway latency histogram; a synthetic signed webhook every 5 minutes (P5-S05)",
        "Design brief section 7; ABDM 30-second window from the features doc (F8). Razorpay expects an answer within 5 s and Meta retries for up to 7 days (design brief section 11). Not verified: ABDM's 30-second window (also flagged in the research notes) and the other providers' timeouts",
    ),
    nfr(
        "NFR-PERF-6",
        "Web pages in the staff console, patient web app and ops console load and respond fast on Indian mobile networks.",
        "Largest Contentful Paint p75 < 2.5 s on a mid-range Android phone over 4G; any staff action that calls the API shows its result in < 2 s at p95",
        "Lighthouse CI on key routes per pull request (mobile profile); real-user timings collected by the BFF",
        "ICMR RFP 05.06.2026 and Odisha RFP 2026 ('2 second response time'); LCP threshold Proposed",
    ),
    # Availability
    nfr(
        "NFR-AVAIL-1",
        "Patient channels (WhatsApp and SMS processing, AI voice, web chat) and the staff console are available every month, excluding announced maintenance of at most 4 hours a month between 00:00 and 05:00 IST (window Proposed).",
        ">= 99.9% per calendar month (about 43 minutes of downtime in a 30-day month)",
        "Synthetic checks every minute from outside the VPC (P5-S05); monthly SLA report on the status page (P5-S08)",
        "Design brief section 7; ICMR RFP 2026 (99.9%); Odisha RFP 2026 (>= 99%, penalties below 99.9%). Supabase offers a 99.9% uptime SLA only on its Enterprise plan (design brief section 11), so production needs that plan or another database host",
    ),
    nfr(
        "NFR-AVAIL-2",
        "If the Mumbai region is lost, data loss and recovery time stay within contract limits.",
        "RPO <= 5 minutes; RTO <= 4 hours, recovering into Hyderabad (`ap-south-2`)",
        "Quarterly restore drill and yearly region game day with measured times (P1-S09, P1-S10)",
        "Design brief section 7. Supabase keeps backups in the project's region and point-in-time restores cause downtime (design brief section 11), so the region-loss RPO depends on our own replicated dumps or a cross-region replica. Not verified: whether Supabase can run a read replica in `ap-south-2` that meets a 5-minute RPO; the first drill must measure it",
    ),
    nfr(
        "NFR-AVAIL-3",
        "Critical (Sev 1) incidents are answered and fixed fast.",
        "First response <= 15 minutes (Proposed); resolution <= 4 hours",
        "Incident and support records (P5-S06, E05-S11); monthly report",
        "Odisha RFP 2026 (critical incident resolution within 4 hours); response time Proposed",
    ),
    nfr(
        "NFR-AVAIL-4",
        "When Vertex AI, Meta WhatsApp, an SMS provider or a HIS is unavailable, patients still get a useful reply and no inbound message is lost.",
        "Fallback reply with the hospital's phone number within 10 s of the failure (Proposed); 0 inbound messages lost, all processed after recovery",
        "Fault-injection tests in staging before each release (block Vertex, return 5xx from provider mocks)",
        "Proposed; extends the Phase 1 fallback pattern (`docs/architecture/hld-lld.md` A7, Errors)",
    ),
    nfr(
        "NFR-AVAIL-5",
        "Deploys and database migrations cause no visible downtime and roll back automatically when unhealthy.",
        "Error rate during a deploy < 0.1%; automatic rollback within 10 minutes of failed health checks (Proposed)",
        "Deployment metrics per release; rollback drill every quarter",
        "ADR-224; targets Proposed",
    ),
    # Scalability
    nfr(
        "NFR-SCAL-1",
        "The pooled platform grows without schema or code changes.",
        "200 tenants, 1,000 facilities and 5 million appointments a year in the pooled database while meeting the PERF targets (sizing Proposed)",
        "Capacity test with synthetic data in staging before R2 GA",
        "Proposed",
    ),
    nfr(
        "NFR-SCAL-2",
        "Every process type (api, gateway, worker, scheduler, voice-agent) scales horizontally, with no conversation or rate-limit state held only in process memory.",
        "3 or more replicas of api, gateway and worker serve traffic without sticky sessions; the scheduler always has exactly 1 leader",
        "Chaos test: stop a replica mid-conversation; the conversation resumes from its Postgres checkpoint",
        "ADR-201, ADR-210; Phase 1 keeps this state in memory (`docs/architecture/hld-lld.md:242-246`)",
    ),
    nfr(
        "NFR-SCAL-3",
        "One busy tenant cannot slow the others (noisy neighbour).",
        "A tenant at 10 times its normal message rate is throttled at its plan limit and raises other tenants' p95 latency by < 10%",
        "Load test with one hot tenant in staging before each plan GA",
        "AWS Well-Architected SaaS Lens PERF 1 (per-tenant throttling); target Proposed",
    ),
    # Security
    nfr(
        "NFR-SEC-1",
        "The product meets a defined security verification level.",
        "OWASP ASVS 5.0 Level 2 for the whole product; Level 3 for identity, payments and compliance modules",
        "ASVS checklist reviewed by the security lead per release; VAPT scope (P7-S05)",
        "Design brief section 7; OWASP ASVS 5.0.0 (May 2025)",
    ),
    nfr(
        "NFR-SEC-2",
        "Staff and operators sign in with a second factor, sessions expire, and revocation is fast.",
        "MFA for 100% of staff and operators; sessions end after 60 minutes idle or 12 hours absolute; revocation effective within 60 s",
        "Integration tests; monthly report of active users without MFA (expected 0)",
        "Odisha and ICMR RFPs 2026 (MFA); Phase 1 session limits (`apps/backend/src/clinic/services/staff_auth.py:42-43`); revocation time Proposed",
    ),
    nfr(
        "NFR-SEC-3",
        "Data is encrypted at rest and in transit, with per-tenant keys for envelope-encrypted secrets.",
        "AES-256 at rest for every data store and backup (KMS); TLS 1.2 or higher on every endpoint; customer-managed KMS key for dedicated tenants",
        "AWS Config rules; TLS scan in DAST (P7-S03)",
        "ICMR and Odisha RFPs 2026 (AES-256); ADR-212. Not verified: Supabase's at-rest encryption algorithm",
    ),
    nfr(
        "NFR-SEC-4",
        "Known vulnerabilities are blocked at merge and fixed on time.",
        "0 unresolved critical or high findings at merge (SAST, dependency, secret, container and IaC scans); remediation within 7 days (critical), 30 days (high), 90 days (medium), 180 days (low) (Proposed)",
        "CI gates (P7-S01); weekly vulnerability register report (P7-S08)",
        "P7 scope in the design brief; time limits Proposed",
    ),
    nfr(
        "NFR-SEC-5",
        "An independent penetration test is passed before the Hospital plan GA and every year.",
        "VAPT by a CERT-In-empanelled auditor before R2 GA and every 12 months; all critical and high findings closed and retested before go-live",
        "Auditor report and retest letter (P7-S05)",
        "ICMR RFP 2026 (VAPT by a CERT-In-empanelled agency before deployment); Odisha RFP 2026 (20% of payment on VAPT)",
    ),
    nfr(
        "NFR-SEC-6",
        "No tenant can read or change another tenant's data through any table, API, channel, queue, search index or file path.",
        "0 cross-tenant reads or writes; 100% of tenant tables and tenant-scoped endpoints covered by the isolation suite; CI fails on any leak (coverage target Proposed)",
        "Isolation suite on every pull request (P2-S10)",
        "ADR-204; AWS SaaS Lens, Tenant Isolation",
    ),
    # Privacy
    nfr(
        "NFR-PRIV-1",
        "All personal data, logs, backups, traces and LLM processing stay in India.",
        "100% of stores and processors in `ap-south-1`, `ap-south-2` or Vertex AI `asia-south1`; 0 foreign processors receive patient data",
        "Quarterly review of the sub-processor register (E02-S10) and the AWS Config region inventory. Supabase platform logs are stored in the EU, so SQL text never carries personal data (parameterised queries only, `log_statement` off for app roles, no pgaudit on tables with personal data), checked on a sample each quarter",
        "ADR-228; BRD F2; design brief section 11 (Supabase Data Residency FAQ v1, 6 Oct 2026; staying on Supabase is an open owner decision, ADR-203 re-check)",
    ),
    nfr(
        "NFR-PRIV-2",
        "Application, security and audit logs are kept long enough for Indian law.",
        "365 days in `ap-south-1` (covers CERT-In's 180 days in India and DPDP Rules r.6(1)(e) one year)",
        "AWS Config check of log retention; S3 Object Lock policy on the archive (P5-S07)",
        "CERT-In Directions 28 Apr 2022; DPDP Rules 2025 r.6(1)(e)",
    ),
    nfr(
        "NFR-PRIV-3",
        "Data principal rights requests are answered on time.",
        "100% closed within 90 days; internal target 30 days by default (Proposed, tenant-configurable)",
        "Rights desk timer report (E02-S04)",
        "DPDP Rules 2025 r.14(3): 90 days is the ceiling for grievance responses, with no separate shorter deadline for access, correction or erasure (design brief section 11, from the research notes); internal target Proposed",
    ),
    nfr(
        "NFR-PRIV-4",
        "Breaches are reported within legal deadlines, and affected hospitals hear from us first.",
        "CERT-In report within 6 hours of noticing; detailed report to the Data Protection Board within 72 hours (filed by the hospital as data fiduciary, with our details); affected hospitals told within 6 hours of our noticing (Proposed)",
        "Breach console timers (E02-S08); tabletop exercise every 6 months (P7-S09)",
        "CERT-In Directions 28 Apr 2022; DPDP Rules 2025 r.7(2); processor notice time Proposed",
    ),
    nfr(
        "NFR-PRIV-5",
        "An approved erasure removes the person from every store, including AI memory.",
        "Completed across Postgres, pgvector, LangGraph checkpoints, Langfuse traces and S3 within 30 days of approval (Proposed) and always inside 90 days; verification finds 0 remaining identifiers",
        "Erasure certificate per request (E02-S06, E02-S07); monthly sample audit",
        "BRD F2 (erasure also wipes AI memory and traces); timing Proposed",
    ),
    nfr(
        "NFR-PRIV-6",
        "Identifiers are removed before text reaches an AI model or a trace.",
        "Recall >= 0.95 and precision >= 0.90 per entity type on a labelled set of 500+ Indian messages (Aadhaar, PAN, voter ID, phone, email, ABHA, UHID) (Proposed)",
        "CI test on every change to recognisers (P6-S03)",
        "BRD F2 (privacy shield); thresholds Proposed",
    ),
    nfr(
        "NFR-PRIV-7",
        "Aadhaar numbers are never stored.",
        "0 Aadhaar numbers in any database, log, trace, checkpoint or file; values found by Presidio's Aadhaar recogniser are replaced before storage",
        "Weekly scan of databases, logs and traces; unit tests",
        "Aadhaar Act s.8A(4) and s.29 (design brief section 7)",
    ),
    nfr(
        "NFR-PRIV-8",
        "Logs and audit rows never hold secrets or sensitive personal data.",
        "0 secrets, tokens, OTPs, full phone numbers or clinical text in logs and audit rows; phone numbers masked to the last 4 digits",
        "Redaction test corpus in CI (P5-S02); weekly sample scan in production",
        "Design brief section 7",
    ),
    # Observability
    nfr(
        "NFR-OBS-1",
        "Every log line, span and metric carries the IDs needed to follow a request, and host clocks are synchronised.",
        "100% structured JSON with `request_id`, `trace_id` and `tenant_id` (where a tenant applies); clock drift < 100 ms (Proposed)",
        "Log schema test in CI; time-sync metrics",
        "P5 scope in the design brief; BRD stack (clocks synced to NIC or NPL time servers). CERT-In requires clocks synced to NIC or NPL time servers and allows UTC when the time zone is recorded (design brief section 11). Not verified: whether Amazon Time Sync Service meets that direction or a NIC/NPL-traceable source is needed",
    ),
    nfr(
        "NFR-OBS-2",
        "Reliability problems page the on-call engineer while there is still error budget left.",
        "Fast burn (2% of the monthly error budget used in 1 hour) pages within 5 minutes; slow burn (10% in 3 days) opens a ticket (Proposed)",
        "Alert rules tested with synthetic error injection in staging (P5-S03)",
        "Proposed (multiwindow burn-rate alerting)",
    ),
    nfr(
        "NFR-OBS-3",
        "Outages are detected from outside and communicated quickly on the status page.",
        "Synthetic checks every minute per component; status page updated within 10 minutes of a confirmed Sev 1 or Sev 2 incident (Proposed)",
        "Compare incident timelines with status page history each month (P5-S05, P5-S08)",
        "BRD F5 (public status page with uptime against the SLA); timings Proposed",
    ),
    nfr(
        "NFR-OBS-4",
        "Every business write and security event is audit-logged with full context.",
        "100% of writes produce an audit row with actor, tenant, action, entity, before/after hash, request ID, IP and user agent",
        "Contract test per mutating endpoint listed in the OpenAPI document (write, then assert the audit row)",
        "Design brief section 7",
    ),
    nfr(
        "NFR-OBS-5",
        "The audit log is tamper-evident and verifiable by the hospital.",
        "Per-tenant hash chain verified daily; chain head anchored daily to S3 Object Lock; any break alerts within 24 hours",
        "Daily verification job; tamper test in staging each release (E02-S09)",
        "ADR-225; Odisha RFP 2026 ('immutable audit trails')",
    ),
    # Cost
    nfr(
        "NFR-COST-1",
        "Usage is counted exactly for invoices and reconciles with provider records.",
        "Invoiced quantities equal the ledger exactly; ledger and provider records differ by <= 0.5% a month (Proposed)",
        "Monthly reconciliation report before invoices are sent (E05-S07)",
        "BRD ('usage is recorded in the database as it happens'); Azure 'Measure consumption' guidance; tolerance Proposed",
    ),
    nfr(
        "NFR-COST-2",
        "Cost of goods sold is known per tenant and cloud spend is watched.",
        "Monthly gross margin per tenant after WhatsApp, SMS, telephony, AI tokens and minutes, and allocated hosting; AWS Budgets alerts at 80% and 100% per account (Proposed)",
        "Business KPI report (E05-S12); budget alarm test",
        "BRD 'Numbers we run the business on'; budget thresholds Proposed",
    ),
    nfr(
        "NFR-COST-3",
        "A WhatsApp booking stays within the unit cost the pricing assumes.",
        "<= ₹1.8 all-in at list prices per booking chat (six bot replies, a confirmation, two reminders and AI tokens)",
        "Monthly unit-cost report from the ledger",
        "`research_notes/Hospital SaaS phase 2 additions/saas_commercial_model.md` section 2.5 (estimate ₹1.3-1.8, not measured)",
    ),
    # Accessibility
    nfr(
        "NFR-A11Y-1",
        "Staff, patient and ops web apps are accessible.",
        "WCAG 2.2 AA: 0 serious or critical axe violations per route in CI; text contrast >= 4.5:1; full keyboard operation with visible focus; manual screen-reader pass (NVDA and TalkBack) per release",
        "axe checks in Playwright per route; manual checklist per release",
        "Proposed (WCAG 2.2 AA); Odisha RFP 2026 requires accessibility testing in the pre-go-live audit. Not verified: whether GIGW applies to private-hospital buyers",
    ),
    nfr(
        "NFR-A11Y-2",
        "Patient pages work on small, slow phones.",
        "Usable at 360 px width and 200% zoom; first load <= 500 KB on patient pages; touch targets >= 24 x 24 CSS px (Proposed)",
        "Playwright mobile profiles; Lighthouse CI",
        "Proposed (WCAG 2.2 success criterion 2.5.8, target size)",
    ),
    # Internationalisation
    nfr(
        "NFR-I18N-1",
        "Patient-facing text is translatable and Indic scripts render everywhere.",
        "All patient-facing text from UTF-8 message catalogues; English and Hindi at R1; tenant regional languages at R2 from staff-approved translations; Indic scripts render in PDFs, Unicode SMS templates and WhatsApp",
        "Pseudo-locale test catches hard-coded strings; PDF render test per script",
        "BRD F10; Odisha RFP 2026 ('Unicode based')",
    ),
    nfr(
        "NFR-I18N-2",
        "Times and money are stored once and shown the Indian way.",
        "Times stored as UTC `timestamptz` and shown and scheduled in the branch's IANA time zone; money stored as integer paise and shown as ₹ with Indian digit grouping (for example ₹1,50,000.00)",
        "Unit tests for formatting and scheduling",
        "ADR-229; Phase 1 time handling (`docs/architecture/hld-lld.md` A7, Time)",
    ),
    # AI
    nfr(
        "NFR-AI-1",
        "Prompt, model and agent-graph changes ship only when evaluations pass.",
        "Overall score at or above the last accepted baseline (31/38 at production settings in AEV-PROD-06) and 100% on emergency, medical-advice refusal and prompt-injection scenarios; each scenario passes in 2 runs (Proposed)",
        "CI eval job on every relevant pull request (P6-S06)",
        "Phase 1 `docs/tracking/user-story-tracker.md` E7-S5; thresholds Proposed",
    ),
    nfr(
        "NFR-AI-2",
        "Deterministic guard nodes surround every LLM call.",
        "Emergency filter before every call (0 model calls on emergency messages); grounding check after every call (0 ungrounded slots, times, fees or prices in evals)",
        "Eval scenarios EM-01..03 and grounding checks; unit tests of the guard nodes",
        "Design brief section 7; Phase 1 `agent/guardrails.py` and `agent/grounding.py`",
    ),
    nfr(
        "NFR-AI-3",
        "People approve AI drafts before anything reaches a patient.",
        "0 patient-facing messages sent from an AI draft without a recorded staff approval, except the Phase 1 database-grounded booking flow with its Confirm gate",
        "Audit query per release; eval scenario that tries to send an unapproved draft",
        "Design brief section 7 (AI rule)",
    ),
    nfr(
        "NFR-AI-4",
        "AI use is limited per tenant and can be switched off quickly.",
        "Per-tenant calls per minute and daily token budget from the plan; alerts at 80% of the monthly AI allowance; kill switch effective within 60 s (Proposed)",
        "P6-S08 tests; quarterly kill-switch drill",
        "AWS Prescriptive Guidance on multi-tenant agentic AI (throttling at the agent edge and on LLM calls); targets Proposed",
    ),
    nfr(
        "NFR-AI-5",
        "LLM calls use Vertex AI in Mumbai with no stored keys and no data-retention features.",
        "100% of calls to Vertex AI `asia-south1` through workload identity federation; no API keys; implicit caching off project-wide (`cacheConfig` with `disableCache: true`); no Google Search grounding on patient flows",
        "Startup configuration check that fails closed; egress logs",
        "ADR-213; features doc (free-tier content is used to improve Google's products); design brief section 11 (implicit caching is on by default; abuse-monitoring prompt logging is waived only under a Google Cloud Master Agreement; in-India processing is guaranteed only with Single Zone Provisioned Throughput)",
    ),
]
