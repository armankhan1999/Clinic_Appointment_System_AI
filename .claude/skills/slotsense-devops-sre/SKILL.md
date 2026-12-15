---
name: slotsense-devops-sre
description: Cloud platform and SRE rules for SlotSense AI on AWS Mumbai (ap-south-1) with Hyderabad (ap-south-2) DR - AWS Organizations account and network layout, Terraform conventions (modules, S3 state with lockfile, plan in CI, no click-ops), ECS Fargate deploys with circuit-breaker rollback and EC2 for LiveKit, GitHub Actions OIDC, secrets and KMS, image build/scan/sign, OpenTelemetry to CloudWatch (no X-Ray SDK, no Managed Grafana in India), SLOs and alerts, runbooks, DR (opt-in Region, quotas, Cognito replica limits), Supabase plan facts, CERT-In and DPDP log rules, and cost hygiene. Use for ANY infrastructure, CI/CD, deployment, observability, alerting, backup, DR, cost or environment work.
when_to_use: '"AWS", "Terraform", "ECS", "Fargate", "EC2", "VPC", "CloudFront", "WAF", "KMS", "Secrets Manager", "GitHub Actions", "OIDC", "deploy", "rollback", "pipeline", "Docker image", "ECR", "OpenTelemetry", "CloudWatch", "alarm", "SLO", "runbook", "disaster recovery", "backup", "Hyderabad", "cost", "Supabase plan"'
---

# Platform engineering and SRE for SlotSense AI

Phase 1 runs on one Windows PC (`scripts/start.ps1`, D-31) with CI on GitHub Actions
(`.github/workflows/ci.yml`). Phase 2 epic P1 builds the AWS platform; P5 builds observability, SLOs and
operations. Everything is code, everything is in India, and every deploy can be rolled back.

## Fixed inputs

- Compute in AWS `ap-south-1`; DR in `ap-south-2` (user decision). Hyderabad is an **opt-in Region**: enable
  it in every account that uses it; quotas there are lower.
- App processes (`api`, `gateway`, `worker` groups `edge`/`agent`/`heavy`/`default`, `scheduler`,
  `voice-agent`, the Next.js apps) on **ECS Fargate**; LiveKit on **EC2** (Fargate is awsvpc-only,
  LiveKit needs host networking).
- Hosts and routing (LLD 7.1, 12.1-12.2; Proposed FE-01): each app on its own host (staff console,
  tenant patient domains, IP-restricted ops host, static site), webhooks on a separate hooks host served
  only by `gateway`; CloudFront and the ALB route `/api/*` straight to `api` on the same origin, so the
  Next.js rewrite is development-only and the API must trust the ALB's `X-Forwarded-For` hop.
- Database: Supabase Postgres in Mumbai (Team plan + HIPAA add-on is the floor; the 99.9% SLA needs
  Enterprise), reached over PrivateLink from our VPC; RDS/Aurora for customer-managed-key tenants.
- Observability: OpenTelemetry SDK -> ADOT collector -> CloudWatch. **No X-Ray SDK** (maintenance mode
  since 25 Feb 2026); **Amazon Managed Grafana is not available in Mumbai or Hyderabad**.

Verified facts and URLs: [references/aws-foundation.md](references/aws-foundation.md). Research notes:
`phase 2/source/research/cloud-aws-vertex.md` and `data-ai-infra.md`. The HLD deployment view and LLD
sections 6.8 (process types), 8.4 (queues and alarms) and 12.2 (edge routing) are authoritative for our
side.

## Non-negotiables

1. **No click-ops.** Every AWS resource is Terraform in `infrastructure/terraform/` (planned in P1).
   A console change is drift: record it, port it to code the same day, or revert it.
2. **State:** S3 backend with `use_lockfile = true`, bucket versioning on, encryption with a KMS key;
   DynamoDB locking is deprecated. One state per environment and stack.
3. **CI plans, protected environments apply.** `terraform plan` runs on every pull request; apply runs only
   from a GitHub environment with required reviewers, through an OIDC role whose trust policy pins the
   repository and environment. No long-lived AWS keys anywhere.
4. **Build once, deploy by digest.** One image per commit for all backend process types; scanned, SBOM
   produced, signed; deployed to dev -> staging -> prod by digest.
5. **Safe deploys:** ECS rolling deployments with the deployment circuit breaker and `rollback = true`;
   Alembic migrations run as a gated pre-deploy job and are expand/contract only (ADR-224).
6. **Secrets:** Secrets Manager for platform secrets; tenant integration credentials KMS-encrypted in
   Postgres; multi-Region KMS keys created as such from day one (single-Region keys cannot be converted).
7. **Data and logs stay in India:** CloudWatch Logs in `ap-south-1`, retention set on every log group,
   audit and security logs archived to S3 Object Lock; no personal data in log-group names, tags, metric
   dimensions or resource names.
8. **Least privilege:** one IAM task role per process type, scoped to its queues, buckets, keys and
   secrets; no wildcard actions on data services; security groups deny by default. People with
   production, AWS or operator access are vetted and removed within 24 hours of leaving or changing role,
   with a quarterly access review (`P7-S11`, Proposed values).

Pipeline and Terraform details: [references/terraform-and-pipeline.md](references/terraform-and-pipeline.md).

## Observability and SLOs (P5)

- Logs: JSON from structlog to stdout, shipped to CloudWatch Logs; every line has `request_id` and, in
  Phase 2, `tenant_id`; never personal data (`slotsense-backend-standards`).
- Traces and metrics through ADOT; RED metrics per process and endpoint, queue depth and age per queue,
  DLQ depth, breaker state per provider, LLM tokens and latency, Supabase connections.
- SLOs from the backlog NFRs (`SlotSense-AI-Phase-2-Product-Backlog.html#NFR-AVAIL-1` and so on):
  99.9% per calendar month for patient channels and the staff console (`NFR-AVAIL-1`, an error budget of
  43.2 minutes in a 30-day month); `NFR-PERF-1`..`6` latency; `NFR-OBS-2` pages on fast burn (2% of the
  30-day error budget in 1 hour) within 5 minutes and tickets slow burn (10% in 3 days); `NFR-OBS-3` synthetic
  checks every minute per component. Alert on error-budget burn, not on single errors.
- Every alert links to a runbook entry. Details:
  [references/observability-and-slos.md](references/observability-and-slos.md).

## DR, compliance logs and cost

- Targets (`NFR-AVAIL-2`): RPO <= 5 min, RTO <= 4 h for loss of `ap-south-1`, recovering into
  `ap-south-2`. Not verified that Supabase can deliver this across Regions (backups stay in the project's
  Region; `ap-south-2` availability on Supabase is Not verified). Say so in every DR document and test the
  plan.
- CERT-In: report incidents within 6 hours; keep ICT logs 180 days rolling in India; NTP traceable to
  NIC/NPL or the cloud's native time service, with the time zone recorded. DPDP: keep logs of processing
  at least one year. `NFR-PRIV-2` sets 365 days in `ap-south-1`; the leap-year question is in
  [references/dr-logs-and-cost.md](references/dr-logs-and-cost.md).
- Cost: tag everything, budget per account, track unit cost per tenant from the metering ledger.
- Details: [references/dr-logs-and-cost.md](references/dr-logs-and-cost.md).

## How to work an infrastructure task

1. Read the task, P1/P5 stories, ADR-202/203/210/211/212/223/224/228, and the security controls.
2. Write the change as Terraform in a module; run `terraform fmt -check`, `terraform validate` and the
   plan for the target environment; read the plan line by line (no unexpected destroy or replace).
3. Add or update alarms, dashboards and the runbook in the same change.
4. Apply to `dev` through the pipeline; verify with real requests, logs and metrics; then staging.
   Production applies only with the user's approval.
5. Hand-off with the plan summary, apply output, verification evidence, cost impact and rollback steps.

## Review checklist

- [ ] Terraform only; module reuse; pinned provider versions; plan reviewed; no secrets in state outputs
      or variables files.
- [ ] Data in `ap-south-1` (DR `ap-south-2`); no foreign Region for personal data, logs or backups.
- [ ] IAM least privilege per process; OIDC trust pinned to repo and environment.
- [ ] Encryption with KMS (multi-Region keys where DR needs them); TLS everywhere.
- [ ] Health checks, circuit-breaker rollback, alarms with runbooks, log retention set.
- [ ] DR impact considered (quota, replication, opt-in Region); cost impact stated.
