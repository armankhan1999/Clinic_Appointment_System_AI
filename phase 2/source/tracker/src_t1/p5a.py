"""P5 Observability, SLOs and operations: stories S01-S04."""

from common import BE_AGENT, OPS_AGENT, qa, story, t

story(
    "P5-S01",
    t("OPS", "Run the ADOT collector with tail sampling and non-blocking export to CloudWatch",
      "`infrastructure/terraform/modules/observability/`: AWS Distro for OpenTelemetry collector (sidecar per task or a gateway service) "
      "receiving OTLP, exporting traces to the CloudWatch and X-Ray backend over OTLP (no X-Ray SDK, maintenance mode since 25 Feb 2026), "
      "metrics and logs to CloudWatch in `ap-south-1`; tail sampling keeps 10% of normal traces and 100% of traces with errors or longer "
      "than 5 s (Proposed); an alarm when the collector is down. Done when: P5-S01-AC2 holds and the collector-down alarm fires "
      "(P5-S01-AC4).",
      8, acs=[2, 4], deps=["P1-S03-T03"]),
    t("BE", "Initialise OpenTelemetry in every process with safe span attributes",
      "`apps/backend/src/clinic/shared/observability.py` (moved from `clinic/observability.py`): SDK setup for api, gateway, worker, "
      "scheduler and voice-agent with resource attributes for process type and release version and `tenant_id` on spans; an "
      "export-side span processor that drops attributes outside an allow-list and any value matching names, phone numbers, message text "
      "or tokens; a bounded batch processor that drops telemetry rather than blocking requests. Done when: P5-S01-AC3 passes and request "
      "latency rises by no more than 5 ms at p95 with the collector down (P5-S01-AC4).",
      8, acs=[3, 4], deps=["T01"]),
    t("BE", "Propagate trace context through SQS, the database and outbound calls",
      "W3C `traceparent` carried in the message envelope (backend LLD 8.1) and continued by consumers; SQLAlchemy spans without statement "
      "parameters; httpx spans from `shared/http.py`; `request_id` as a span attribute so a trace can be found by request ID. Done when: "
      "a WhatsApp message produces one trace linking gateway, SQS, worker, database and provider spans, searchable by request ID within 2 "
      "minutes (P5-S01-AC1).",
      6, acs=[1], deps=["T02", "P4-S02-T03"]),
    t("BE", "Trace each agent step and tool call with model, tokens and latency but no content",
      "Instrument the Phase 1 agent loop (`apps/backend/src/clinic/agent/loop.py`, `llm.py`, `tools.py`) now and the LangGraph nodes when "
      "they land (E10-S01): one span per node or tool call with model ID, input and output token counts and latency; prompt and reply "
      "text never go on spans (content goes only to Langfuse after redaction, P6-S04). Done when: P5-S01-AC5 passes.",
      4, acs=[5], deps=["T02"]),
    t("SEC", "Review telemetry for personal data and residency",
      "Verifies CTL-58 (security logging, retention and time) and CTL-42 (residency): traces stay in `ap-south-1`, the attribute "
      "allow-list blocks personal data, and sampling keeps error traces. Done when: findings closed (P5-S01-AC3).",
      2, acs=[3], deps=["T02"]),
    t("DOC", "Add the telemetry variables to `.env.example` and document trace lookup",
      "Add `OTEL_SERVICE_NAME` and the exporter variables from backend LLD 11.2 to `.env.example`, and a runbook section on finding a "
      "trace by request ID and what span attributes are allowed. Done when: the `.env.example` check passes (P5-S01-AC1, AC3).",
      1, acs=[1, 3], deps=["T03"], agent=OPS_AGENT),
    qa("Automate the tracing acceptance tests",
       "`apps/backend/tests/integration/test_tracing.py` with an in-memory exporter, and a dev-environment check: one linked trace for a "
       "WhatsApp message found by request ID within 2 minutes (AC1); a failing request keeps its full trace under the sampling policy "
       "(AC2); the exporter-side filter test feeds spans with names, phone numbers, message text and tokens and asserts none is exported "
       "while `tenant_id`, process type and release remain (AC3); with the collector stopped, p95 latency rises by at most 5 ms and the "
       "alarm fires (AC4); an agent turn shows node and tool spans with model, tokens and latency and no content (AC5). Done when: all "
       "pass.",
       8, deps=["T03", "T04", "T05"]),
)

story(
    "P5-S02",
    t("BE", "Write one JSON log line per event with the required fields only",
      "structlog processor chain in `apps/backend/src/clinic/shared/observability.py`: `timestamp` (UTC), `level`, `process`, "
      "`request_id`, `trace_id`, `tenant_id` when known, `event`, plus allow-listed fields; any other key is dropped. Done when: "
      "P5-S02-AC1 passes.",
      4, acs=[1], deps=["P5-S01-T02"]),
    t("BE", "Redact phone numbers, OTPs, tokens, Aadhaar-like numbers and message text from logs",
      "A redaction processor extending the Phase 1 list (`observability.py:23-36`): phone numbers masked to the last 4 digits; OTPs, "
      "access tokens, Aadhaar-like 12-digit numbers (Verhoeff check) and free message text become `[REDACTED:<type>]`; a test corpus of "
      "at least 200 cases in `apps/backend/tests/unit/fixtures/redaction_corpus.jsonl`. Done when: P5-S02-AC2 passes.",
      6, acs=[2], deps=["T01"]),
    t("OPS", "Enforce 365-day log retention and audited log access",
      "Every CloudWatch log group in `ap-south-1` gets 365-day retention (NFR-PRIV-2) through Terraform, with an AWS Config rule reporting "
      "any group with less; engineers search logs only through an audited log-reader role (CloudTrail records each query session) that "
      "sees the redacted form. Done when: P5-S02-AC3 and AC4 hold.",
      4, acs=[3, 4], deps=["P5-S01-T01"]),
    t("SEC", "Review log redaction and log access",
      "Verifies CTL-58 (security logging) and the never-log rule for secrets, tokens, OTPs, full phone numbers and clinical text "
      "(design brief section 7); reviews the corpus for Indian formats. Done when: findings closed (P5-S02-AC2, AC4).",
      3, acs=[2, 4], deps=["T02", "T03"]),
    qa("Automate the structured-logging acceptance tests",
       "`apps/backend/tests/unit/test_log_format.py` and `test_log_redaction.py`: each event is one JSON line with only the allowed fields "
       "(AC1); the 200+ case corpus passes (AC2); `infrastructure/tests/test_log_retention.py` asserts every group keeps 365 days and the "
       "Config rule is compliant (AC3); the log-reader role's query is recorded in CloudTrail and results contain only redacted values "
       "(AC4). Done when: all pass.",
       6, deps=["T04"]),
)

story(
    "P5-S03",
    t("OPS", "Define SLIs and SLOs in code with error-budget dashboards",
      "`infrastructure/observability/slos.yaml` rendered by Terraform into CloudWatch Application Signals SLOs or metric-math SLOs: "
      "availability 99.9% (staff console; patient channels with AI voice calls answered or transferred), staff read p95 < 300 ms, "
      "patient reply p95 < 5 s, webhook intake 99.95% answered without a 5xx or timeout, webhook acknowledgement p99 < 2 s, reminders "
      "sent within 5 minutes of due 99.5% (Proposed); a dashboard showing each rolling 30-day value and remaining budget. "
      "Done when: P5-S03-AC1 holds.",
      8, acs=[1], deps=["P5-S01-T01"]),
    t("OPS", "Page on-call within 5 minutes on a fast error-budget burn",
      "Burn-rate alarm per SLO for 2% of the 30-day error budget in 1 hour, routed to the on-call rota (P5-S04) with severity and runbook "
      "link. Done when: P5-S03-AC2 holds (NFR-OBS-2).",
      3, acs=[2], deps=["T01"]),
    t("OPS", "Store a monthly SLO report per journey and feed the status page",
      "Monthly job (scheduled pipeline step `infrastructure/observability/slo_report.py`, or the `slo.monthly_report` scheduler job of "
      "backend LLD 8.5) that writes a report per journey to S3 and publishes the availability figures used by the status page (P5-S08). "
      "Done when: P5-S03-AC4 holds.",
      4, acs=[4], deps=["T01"]),
    t("DOC", "Add the error-budget release rule to the release checklist",
      "`docs/operations/release-checklist.md`: when a journey has used its whole error budget over the rolling 30 days, a non-urgent release needs the "
      "engineering lead's sign-off recorded in the release notes (Proposed policy). Done when: the checklist template has the field "
      "(P5-S03-AC3).",
      2, acs=[3], agent=OPS_AGENT),
    qa("Automate the SLO acceptance tests",
       "`infrastructure/tests/test_slos.py`: synthetic metric data produces the expected 30-day value and remaining budget per SLO (AC1); "
       "an injected burn crosses the fast-burn rule and pages within 5 minutes in staging (AC2); a checklist lint fails a release-notes "
       "draft without the sign-off when the budget is exhausted (AC3); the monthly job writes one report per journey and the status-page "
       "feed (AC4). Done when: all pass.",
       6, deps=["T02", "T03", "T04"]),
)

story(
    "P5-S04",
    t("OPS", "Build dashboards per process, database, queue and provider, filterable by tenant",
      "CloudWatch dashboards in Terraform for api, gateway, worker, scheduler, database, queues and external providers showing traffic, "
      "errors, latency and saturation, with a `tenant_id` dimension or Logs Insights widgets filterable by tenant. Done when: "
      "P5-S04-AC1 holds.",
      8, acs=[1], deps=["P5-S01-T01"]),
    t("OPS", "Keep alerts as code and fail CI on an alert without severity, owner or runbook",
      "`infrastructure/observability/alerts/*.yaml` rendered into CloudWatch alarms; a lint step in `.github/workflows/terraform.yml` "
      "fails when an alert lacks severity, owner or runbook URL. Done when: P5-S04-AC2 holds.",
      4, acs=[2], deps=["T01"]),
    t("OPS", "Route alerts to a primary and secondary on-call with escalation after 10 minutes",
      "Choose the paging tool (not decided; it must reach Indian phones; record its data location in the sub-processor register if it "
      "receives personal data) and connect CloudWatch alarms through SNS; Sev 1 pages the primary and escalates to the secondary after 10 "
      "minutes without acknowledgement. Done when: P5-S04-AC3 holds in a test page.",
      6, acs=[3], deps=["T02"]),
    t("OPS", "Report noisy alerts weekly",
      "Weekly job that lists alerts which fired more than 5 times in a week without a linked action and posts them for tuning or removal. "
      "Done when: P5-S04-AC4 holds.",
      3, acs=[4], deps=["T02"]),
    t("DOC", "Write a runbook for every alert",
      "`docs/operations/runbooks/alerts/` with one page per alert (meaning, first checks, mitigation, escalation) and an index; each "
      "alert's runbook URL points here. Done when: the alert lint passes with real URLs (P5-S04-AC2).",
      4, acs=[2], deps=["T02"], agent=OPS_AGENT),
    qa("Automate the alerting acceptance tests",
       "`infrastructure/tests/test_alerting.py`: each dashboard has the four signals and a tenant filter (AC1); the lint fails a fixture "
       "alert without owner (AC2); a test Sev 1 at a simulated 02:00 IST pages the primary and escalates after 10 minutes without "
       "acknowledgement using the paging tool's test mode (AC3); the weekly report lists a fixture alert that fired 6 times (AC4). Done "
       "when: all pass.",
       4, deps=["T03", "T04", "T05"]),
)
