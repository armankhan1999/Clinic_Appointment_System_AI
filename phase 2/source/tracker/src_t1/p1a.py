"""P1 Cloud foundation and delivery pipeline: stories S01-S05."""

from common import BE_AGENT, DB_AGENT, OPS_AGENT, qa, story, t

story(
    "P1-S01",
    t("OPS", "Create the `org` Terraform module with six accounts, organisational units and IAM Identity Center",
      "Write `infrastructure/terraform/org/` (applied from the management account): AWS Organizations with OUs and the six accounts "
      "(management, security/log-archive, shared-services, dev, staging, prod) declared in code, IAM Identity Center with MFA-required "
      "permission sets, and the opt-in `ap-south-2` Region enabled in each workload account. Two sealed break-glass IAM users are created "
      "in the management account only. Done when: `terraform apply` produces exactly the six accounts in their OUs (P1-S01-AC1), checked "
      "by `infrastructure/tests/test_landing_zone.py`.",
      8, acs=[1]),
    t("OPS", "Add the Region-guardrail SCP and the organisation trail with Object Lock and a delete alarm",
      "In `infrastructure/terraform/org/`: a service control policy that allows only `ap-south-1` and `ap-south-2`, with an exemption list "
      "for global services (IAM, CloudFront, Route 53, and whatever ACM and WAF for CloudFront need in `us-east-1`; confirm that list in "
      "AWS documentation first, the backlog marks it Not verified). An organisation-wide CloudTrail writing to a bucket in the "
      "log-archive account in `ap-south-1` with S3 Object Lock in compliance mode for 365 days, plus an EventBridge rule and alarm that "
      "raises a security alert within 15 minutes of any delete attempt on that bucket. Done when: `s3:CreateBucket` in `eu-west-3` "
      "from a dev role returns `AccessDenied` and the event is in the trail (P1-S01-AC2), and a delete by any principal, including the "
      "management root user, is refused and alerted (P1-S01-AC3).",
      8, acs=[2, 3], deps=["T01"]),
    t("OPS", "Run a weekly IAM baseline check and page on break-glass use",
      "Scheduled workflow `.github/workflows/iam-baseline.yml` assuming a read-only audit role through OIDC (role created in the `org` "
      "module): lists IAM users with console passwords or access keys in every account and fails unless the only ones are the two sealed "
      "break-glass users. A CloudTrail-based alarm pages on-call whenever a break-glass user signs in. Done when: the check reports 0 "
      "users apart from the two break-glass users and fails on a planted user (P1-S01-AC4).",
      4, acs=[4], deps=["T01"]),
    t("OPS", "Post `terraform plan` on pull requests and require two platform owners to approve `apply`",
      "Workflow `.github/workflows/terraform.yml`: on a pull request touching `infrastructure/terraform/org/**` it runs `terraform plan` "
      "with a plan-only role assumed through GitHub OIDC (trust limited to this repository) and posts the output as a PR comment; "
      "`apply` runs only in the protected GitHub environment `org-apply`, whose required reviewers are the 2 named platform owners. "
      "Actions pinned by commit SHA as Phase 1 does (`.github/workflows/ci.yml:48-49`). Done when: P1-S01-AC5 holds on a test PR.",
      4, acs=[5], deps=["T01"]),
    t("SEC", "Review the landing zone guardrails and logging",
      "Security review of the `org` module, SCP, trail and baseline check. Verifies CTL-66 (least-privilege IAM and account separation), "
      "CTL-58 (security logging and retention), CTL-64 (CI/CD identity) and CTL-71 (secure configuration baselines). Confirms the SCP "
      "exemption list is the minimum needed and the trail bucket refuses deletes in compliance mode. Done when: findings are fixed or "
      "accepted in writing and the review note is linked from the story (P1-S01-AC2, AC3, AC4).",
      3, acs=[2, 3, 4], deps=["T02", "T03"]),
    t("DOC", "Write the landing-zone and break-glass runbook",
      "`docs/operations/runbooks/landing-zone.md`: account map, OU structure, how to request access through IAM Identity Center, the "
      "sealed break-glass procedure (who holds the credentials, paging on use, rotation after use), and the SCP exemption list with its "
      "AWS documentation source. Add the decision to `docs/tracking/decision-log.md`. Done when: the runbook is reviewed by a second "
      "platform owner (P1-S01-AC1, AC4).",
      2, acs=[1, 4], deps=["T03"], agent=OPS_AGENT),
    qa("Automate the landing-zone acceptance checks",
       "`infrastructure/tests/test_landing_zone.py` (pytest + boto3 with read-only roles, run by a scheduled workflow and after each "
       "`org` apply): account and OU listing (AC1); `s3:CreateBucket` in `eu-west-3` from a dev test role expects `AccessDenied` and a "
       "matching trail event (AC2); delete of a canary log object is refused and the alarm fires within 15 minutes (AC3); the baseline "
       "check fails on a planted IAM user in a sandbox account and passes after removal (AC4); a test PR shows the plan comment and an "
       "approval by a non-owner does not unblock `apply` (AC5). Done when: all five checks pass in CI and their report is kept as an "
       "artifact.",
       8, deps=["T04", "T05"]),
)

story(
    "P1-S02",
    t("OPS", "Write the `network` module with three subnet tiers across two Availability Zones",
      "`infrastructure/terraform/modules/network/` applied in `envs/dev`, `envs/staging`, `envs/prod` (separate accounts, no peering or "
      "transit gateway): VPC in `ap-south-1`, public subnets (ALB and NAT only), private-app subnets (ECS tasks), isolated-data subnets "
      "whose route tables have no route to a NAT or internet gateway, all in at least 2 Availability Zones. Done when: P1-S02-AC1 and "
      "P1-S02-AC5 hold in `infrastructure/tests/test_network.py`.",
      8, acs=[1, 5], deps=["P1-S01-T01"]),
    t("OPS", "Add VPC endpoints and VPC flow logs kept 365 days",
      "In the `network` module: gateway endpoint for S3 and interface endpoints for ECR (api, dkr), Secrets Manager, SQS, KMS and "
      "CloudWatch Logs with private DNS; VPC flow logs to a CloudWatch Logs group with 365-day retention. Done when: an ECS task has no "
      "public IP and its traffic to those services shows no NAT bytes (P1-S02-AC2) and a rejected flow reaches CloudWatch Logs within "
      "15 minutes (P1-S02-AC4).",
      6, acs=[2, 4], deps=["T01"]),
    t("OPS", "Generate least-privilege security groups in the module",
      "Security groups produced by the `network` and service modules: the ALB accepts 443 from the internet (80 only redirects to 443); "
      "ECS services accept traffic only from the ALB security group; the data tier accepts nothing from the internet. Done when: an "
      "analyser listing inbound rules finds no other internet ingress (P1-S02-AC3).",
      4, acs=[3], deps=["T01"]),
    t("SEC", "Review network segmentation and reachability",
      "Run AWS Network Access Analyzer (or Reachability Analyzer) against dev and prod and review the module. Verifies CTL-04 (network "
      "segmentation and private connectivity) and CTL-66 (account separation). Done when: no path exists from the internet to ECS other "
      "than through the ALB and no path from dev to prod private addresses (P1-S02-AC3, AC5), with the analyser output attached.",
      3, acs=[3, 5], deps=["T02", "T03"]),
    qa("Automate the network baseline checks",
       "`infrastructure/tests/test_network.py`: route-table assertions for each tier and AZ count (AC1); a test task's ENI has no public "
       "IP and flow logs show endpoint traffic only for the six services (AC2); inbound-rule analysis (AC3); a deliberately rejected "
       "connection appears in CloudWatch Logs within 15 minutes and the group retention is 365 days (AC4); a dev task's TCP connect to a "
       "prod private address times out (AC5). Done when: all pass in the scheduled infrastructure test workflow.",
       8, deps=["T04"]),
)

story(
    "P1-S03",
    t("BE", "Add process entrypoints and one container image for api, gateway, worker and scheduler",
      "Create `apps/backend/src/clinic/entrypoints/{api,gateway,worker,scheduler,migrate}.py` (backend LLD 6.8) and "
      "`apps/backend/Dockerfile` that builds one image from `apps/backend`; each ECS service runs the same image with a different "
      "command (`python -m clinic.entrypoints.<process>`). The api keeps the Phase 1 app factory (`apps/backend/src/clinic/api/app.py`). "
      "Done when: the image starts each process locally with its own command (P1-S03-AC1) and the Phase 1 suite passes.",
      8, acs=[1]),
    t("BE", "Implement health, readiness and graceful SIGTERM shutdown for every process",
      "Keep `/healthz` and `/readyz` with the 5 s database budget (`apps/backend/src/clinic/shared/health.py` `READINESS_TIMEOUT_S`) for api and gateway; add a "
      "health port for worker and scheduler. On SIGTERM each process stops accepting new work, finishes in-flight requests within 30 s "
      "(uvicorn graceful timeout) and exits 0. Done when: `/readyz` returns 503 within 5 s when the database is unreachable "
      "(P1-S03-AC2) and a SIGTERM test exits 0 with no dropped in-flight request (P1-S03-AC5).",
      6, acs=[2, 5], deps=["T01"]),
    t("OPS", "Write the ECS Fargate service module with ALB target groups and health checks",
      "`infrastructure/terraform/modules/ecs-service/`: ECS cluster, four Fargate services from one image tag in the private-app "
      "subnets, ALB with separate target groups for `api` and `gateway` chosen by host name (backend LLD 7.1, frontend LLD 12.2): a "
      "listener rule sends `hooks.<product-domain>` only to `gateway`, and `/api/*` on the app and tenant hosts only to `api`; no other "
      "rule reaches either group. ALB health check on `/healthz` with a timeout of at least 6 s (the readiness budget is 5 s, so a 503 arrives at about 5.1 s), readiness gate on `/readyz`, deregistration delay 30 s and `stopTimeout` 45 s (30 s grace plus 5 s each to stop the health port and close database connections, P1-S03-T02; check the Fargate maximum at cloud time), "
      "scheduler desired count 1. Done when: P1-S03-AC1, AC2, AC4 and AC5 hold in dev.",
      12, acs=[1, 2, 4, 5], deps=["T01", "T02", "P1-S02-T03"]),
    t("OPS", "Configure `api` autoscaling on CPU target tracking",
      "Application Auto Scaling for the `api` service: target tracking at 60% CPU, minimum 2, maximum 10 tasks (Proposed values in the "
      "backlog), scale-in cooldown that respects the 30 s drain. Done when: a doubled load scales out within 5 minutes (P1-S03-AC3).",
      3, acs=[3], deps=["T03"]),
    t("DOC", "Update the operations runbook for the four ECS processes",
      "Rewrite the process sections of `docs/operations/runbook.md` for ECS: what each process does, health and readiness endpoints, "
      "scaling limits, how to drain and restart a service, and where its logs are. Done when: reviewed by on-call (P1-S03-AC2, AC5).",
      2, acs=[2, 5], deps=["T03"], agent=OPS_AGENT),
    qa("Automate the ECS runtime acceptance tests",
       "Dev-environment tests in `infrastructure/tests/test_ecs_runtime.py` plus a k6 script `tests/load/api_read.js` (k6 is a new tool "
       "and needs approval): same image digest and four commands, a request to `hooks.<product-domain>` reaches only `gateway` and `/api/*` "
       "on the app and a tenant host reaches only `api` (AC1); block database egress for 30 s and assert "
       "`/readyz` 503 within 5 s and target deregistration (AC2); double traffic for 10 minutes and assert scale-out within 5 minutes "
       "with read p95 < 300 ms (AC3, NFR-PERF-1); stop the scheduler task and assert the replacement takes the leader lock within 60 s "
       "(AC4, needs P4-S03); SIGTERM during in-flight requests completes them within 30 s with exit code 0 (AC5). Done when: all pass "
       "and the load-test report is attached.",
       12, deps=["T04", "P4-S03-T02"]),
)

story(
    "P1-S04",
    t("OPS", "Create CloudFront distributions with modern TLS and HSTS for every web origin and the API",
      "`infrastructure/terraform/modules/edge/`: distributions for `apps/web`, `apps/patient` (multi-tenant distribution, frontend "
      "LLD 12.1), `apps/ops` and `apps/site`, each with a `/api/*` behaviour to the ALB (frontend decision FE-01, no caching, Host "
      "forwarded); security policy allowing TLS 1.2 and 1.3 only; response-headers policy with `Strict-Transport-Security` max-age of "
      "at least one year; the ALB accepts traffic only from CloudFront (managed prefix list plus a secret origin header). Done when: "
      "P1-S04-AC3 holds.",
      8, acs=[3], deps=["P1-S03-T03"]),
    t("OPS", "Attach AWS WAF managed rules, the auth rate rule and the ops IP allowlist",
      "WAF web ACLs in the `edge` module: managed rule groups for common exploits, known bad inputs and SQL injection; WAF logging to the "
      "log-archive account with rule ID and redacted fields, never the request body; rate-based rule of 2,000 requests per 5 minutes "
      "per IP on `/api/v1/auth/*` (Proposed) with an alarm when more than 20 IPs are blocked in 10 minutes; an IP set of SlotSense office "
      "and VPN addresses that is the only allowed source for `apps/ops`. Confirm whether WAF for CloudFront must be created in "
      "`us-east-1` (Not verified in the backlog). Done when: P1-S04-AC1, AC2 and AC4 hold.",
      8, acs=[1, 2, 4], deps=["T01"]),
    t("SEC", "Review edge protection, TLS and header configuration",
      "Verifies CTL-01 (WAF and DDoS protection), CTL-06 (TLS everywhere) and CTL-22 (security headers). Checks that WAF logs carry no "
      "request bodies or cookies and that `apps/ops` cannot be reached by an origin URL that bypasses CloudFront. Done when: findings "
      "are closed (P1-S04-AC1, AC3, AC4).",
      3, acs=[1, 3, 4], deps=["T02"]),
    qa("Automate the edge security acceptance tests",
       "`infrastructure/tests/test_edge.py` run against staging: a SQL-injection query string on `/api` gets 403 and the log entry has "
       "the rule ID and no body (AC1); a burst from one test IP above the rule gets 429 for the window and the blocked-IP alarm logic is "
       "checked with a lowered threshold in staging (AC2); `sslyze` (new tool, needs approval) shows TLS 1.0/1.1 handshakes fail and "
       "every response has HSTS with max-age at least 31536000 (AC3); a request to `apps/ops` from a non-allowlisted runner gets 403 "
       "before the origin and is logged (AC4). Done when: all pass in CI.",
       8, deps=["T03"]),
)

story(
    "P1-S05",
    t("OPS", "Create the encrypted, versioned state bucket with locking in the shared-services account",
      "Bootstrap `infrastructure/terraform/bootstrap/` for an S3 state bucket (SSE-KMS, versioning, public access blocked) and the lock "
      "mechanism. Decide between S3-native lock files and a DynamoDB lock table for the pinned Terraform version (backlog Not verified; "
      "record the choice against ADR-224). Wire `backend.tf` in each `infrastructure/terraform/envs/*`. Done when: a second concurrent "
      "`apply` waits or fails with a lock error and state is never corrupted (P1-S05-AC1).",
      4, acs=[1], deps=["P1-S01-T01"]),
    t("OPS", "Parameterise every module by Region and add a rule against hard-coded `ap-south-1`",
      "Every module under `infrastructure/terraform/modules/` takes `region` as a variable; add `envs/dr` for `ap-south-2` as a "
      "plan-only stack (network, ECS, ALB, queues); a CI rule (tflint custom rule or a grep check in `.github/workflows/terraform.yml`) "
      "fails on any literal `ap-south-1` outside `envs/`. Done when: `terraform plan` for `ap-south-2` produces the complete stack and "
      "the rule finds nothing (P1-S05-AC3).",
      6, acs=[3], deps=["T01", "P1-S03-T03"]),
    t("OPS", "Run nightly drift detection per environment",
      "Workflow `.github/workflows/terraform-drift.yml`: nightly `terraform plan -detailed-exitcode` per environment with a read-only "
      "role; exit code 2 posts the drifted resource addresses to the platform channel. Done when: a console change to a security group "
      "in dev is reported with its address within 24 hours (P1-S05-AC2).",
      4, acs=[2], deps=["T01"]),
    t("OPS", "Run `terraform fmt`, `validate` and an IaC scanner on every pull request",
      "Extend `.github/workflows/terraform.yml` with `terraform fmt -check`, `terraform validate` and an IaC scanner (Trivy "
      "misconfiguration scan, approved by the owner on 15 Dec 2026 under the install rules in `docs/security/scanners.md`, D-66). "
      "The scanner fails on a security group "
      "open to `0.0.0.0/0` on any port other than 443 and prints the rule ID. Done when: P1-S05-AC4 holds on a test PR.",
      4, acs=[4], deps=["T01"]),
    t("DOC", "Document state, locking, drift handling and adding a Region",
      "`infrastructure/terraform/README.md` and `docs/operations/runbooks/terraform.md`: where state lives, how locking works and how to "
      "clear a stale lock safely, what to do with a drift report, and how to plan a new Region. Done when: reviewed by a second platform "
      "owner (P1-S05-AC1, AC2, AC3).",
      2, acs=[1, 2, 3], deps=["T02", "T03"], agent=OPS_AGENT),
    qa("Automate the Terraform state, drift and scanning checks",
       "Tests in `infrastructure/tests/test_terraform_pipeline.py` and a sandbox workspace: two parallel `apply` runs, the second "
       "blocked or failing on the lock and state readable afterwards (AC1); a scripted console change in a sandbox security group "
       "detected by the drift job with its address (AC2); `plan` for `ap-south-2` succeeds with network, ECS, ALB and queue resources "
       "and the hard-coded Region rule passes (AC3, needs the queues module from P4-S02); a fixture PR opening port 22 to `0.0.0.0/0` "
       "fails with the rule ID (AC4). Done when: all pass.",
       8, deps=["T04", "T05", "P4-S02-T01"]),
)
