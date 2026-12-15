# Observability, SLOs, alerts and runbooks (P5, ADR-223)

## Pipeline

- Application: OpenTelemetry SDK in each process (traces and metrics), structlog JSON logs to stdout with
  the trace id added.
- Collector: AWS Distro for OpenTelemetry (ADOT) as a sidecar or service per environment, exporting to
  CloudWatch (metrics, logs, and traces through CloudWatch's OTLP/X-Ray backend).
- **Do not use the X-Ray SDK or daemon**: "maintenance mode on 25 Feb 2026"; AWS recommends OpenTelemetry
  (ADOT, or CloudWatch agent 1.300025.0 or later).
  Source: https://docs.aws.amazon.com/xray/latest/devguide/xray-instrumenting-your-app.html
- Dashboards: CloudWatch dashboards, or self-hosted Grafana in `ap-south-1` with Amazon Managed Service
  for Prometheus. **Amazon Managed Grafana is not available in Mumbai or Hyderabad**
  (https://docs.aws.amazon.com/general/latest/gr/grafana-service.html).
- Not verified: a per-Region listing for the ADOT collector itself.
- Next.js ships an OpenTelemetry guide (`node_modules/next/dist/docs/app/guides/open-telemetry.md` in each
  app); read it before instrumenting the BFFs.
- Langfuse (AI traces) is separate, self-hosted in Mumbai, with Presidio masking before export
  (`slotsense-ai-engineering`).

## What to measure

| Signal | Where |
|---|---|
| Request rate, errors, duration per route and status (RED) | `api`, `gateway`, Next.js BFFs |
| Queue depth, age of oldest message, DLQ depth | every SQS queue |
| Handler duration, retries, idempotent skips | `worker` |
| Breaker state and provider latency/errors | per provider (Meta, Razorpay, ABDM, Vertex, HIS) |
| LLM tokens, latency, guard blocks, fallbacks | `assistant` (per tenant via the metering ledger) |
| DB pool usage, query latency, connection errors | backend; Supabase metrics |
| Scheduler leader held, job lag | `scheduler` |
| Voice: call setup time, reply latency, transfers | `voice-agent`, LiveKit |

Per-tenant breakdowns come from logs and the metering ledger; keep metric dimensions low-cardinality.

## SLOs and error budgets

| SLO | Target | Source |
|---|---|---|
| Availability, patient channels and staff console | >= 99.9% per calendar month (error budget 43.2 minutes in a 30-day month) | `NFR-AVAIL-1` |
| Staff API latency | p95 < 300 ms reads, < 600 ms writes, server time excluding external calls | `NFR-PERF-1`, `NFR-PERF-2` |
| Patient chat reply | p95 < 5 s from receipt at the gateway (Phase 1 measured p95 20.34 s) | `NFR-PERF-3` |
| Voice reply | p50 about 1.5 s, p95 <= 2.5 s | `NFR-PERF-4` |
| Webhook acknowledgement | p99 < 2 s from receipt to 2xx (Razorpay's own window is 5 s) | `NFR-PERF-5`, Razorpay docs |
| Web pages | LCP p75 < 2.5 s on a mid-range Android over 4G; staff action result < 2 s at p95 | `NFR-PERF-6` |
| Provider outage fallback | fallback reply with the hospital's number within 10 s; 0 inbound messages lost | `NFR-AVAIL-4` (Proposed) |
| Deploys | error rate < 0.1% during a deploy; automatic rollback within 10 minutes of failed health checks | `NFR-AVAIL-5` (Proposed) |

The backlog NFRs (`SlotSense-AI-Phase-2-Product-Backlog.html#NFR-AVAIL-1` and so on) are authoritative.
Note: the 99.9% promise rests on Supabase Enterprise (only Enterprise has an uptime SLA,
https://supabase.com/sla, `phase 2/source/research/data-ai-infra.md`).

Alerting rules:

- Page on fast error-budget burn (`NFR-OBS-2`: 2% of the 30-day error budget in 1 hour pages within 5
  minutes, Proposed) and on user-facing symptoms (availability, latency SLO breach, webhook failures, DLQ
  growth, breaker open for a provider, scheduler leader missing).
- Ticket (not page) on slow burn (10% in 3 days) and on capacity trends.
- Queue alarms from LLD 8.4: age of the oldest message above its budget (inbox 30 s, `agent-turns` 10 s,
  `notifications` 120 s, others 15 min), any message in any DLQ, consumer error rate.
- `NFR-OBS-1`: every log line, span and metric carries `request_id`, `trace_id` and `tenant_id` where a
  tenant applies; host clock drift < 100 ms (Proposed).
- Every alarm has an owner, a severity and a runbook link; no alert without a runbook.

## Synthetic checks and status page

- Synthetic journeys per environment, every minute per component (`NFR-OBS-3`): staff sign-in, booking
  read, patient web booking widget load, webhook endpoint reachability (signed test events where the
  provider allows). Tool Proposed.
- Public status page without personal data (ADR-228), updated within 10 minutes of a confirmed Sev 1 or
  Sev 2 incident (`NFR-OBS-3`, Proposed); Sev 1 first response <= 15 minutes, resolution <= 4 hours
  (`NFR-AVAIL-3`).

## Runbooks (in `docs/operations/runbook.md` until P5 moves them)

Minimum set: deploy and rollback; failed migration; DLQ replay; provider breaker open; revoked provider
authorization; credential and secret rotation; Supabase connection exhaustion; scheduler leader stuck;
restore from PITR; Region failover to Hyderabad; security incident (CERT-In 6-hour report, DPDP Board
notice without delay and detailed report within 72 hours, notice to each affected person); Supabase support
escalation (Team urgent target 24 h, Enterprise 1 h, https://supabase.com/sla).
