"""P1 Cloud foundation and delivery pipeline: stories S06-S10."""

from common import BE_AGENT, DB_AGENT, OPS_AGENT, SEC_AGENT, qa, story, t

story(
    "P1-S06",
    t("OPS", "Create GitHub OIDC deploy roles limited to this repository's deploy branches and tags",
      "In `infrastructure/terraform/modules/ci-identity/`: the GitHub OIDC provider in each workload account and one deploy role per "
      "environment whose trust policy matches only this repository with `ref:refs/heads/dev` (dev), release tags (staging, prod) and "
      "the GitHub environment name; pull requests from forks cannot match. No AWS access key is stored in GitHub secrets. Done when: "
      "P1-S06-AC1 holds.",
      4, acs=[1], deps=["P1-S01-T01"]),
    t("OPS", "Build the deploy workflow: Phase 1 checks, one image, immutable SHA tag, deploy to dev",
      "`.github/workflows/deploy.yml` triggered by a merge to `dev`: reuses the Phase 1 jobs in `.github/workflows/ci.yml` (`uv run ruff "
      "check`, `uv run ruff format --check`, `uv run mypy`, `uv run pytest -q`, and the web checks), builds the image once, pushes it to "
      "ECR with the git SHA as an immutable tag, then registers new task definitions for the four services and updates the dev "
      "services. Done when: a merge to `dev` produces one image and a dev deploy (P1-S06-AC2).",
      8, acs=[2], deps=["T01", "P1-S03-T03"]),
    t("OPS", "Gate Alembic migrations before the ECS update and refuse early contract revisions",
      "A `migrate` job in `deploy.yml` running `python -m clinic.entrypoints.migrate` as `clinic_migrator` before any ECS update, plus "
      "`apps/backend/scripts/migration_gate.py`: reads each pending revision's `PHASE` (expand, switch, contract; data LLD 4.1 rule M-1), "
      "refuses a `contract` revision until the release that stopped using the old shape has run for 7 days (Proposed; release times "
      "from deploy metadata in S3), and stops the deploy on any failure. Runs the platform branch then the tenant branch (data LLD "
      "4.9). Done when: P1-S06-AC3 holds.",
      8, acs=[3], deps=["T02"]),
    t("OPS", "Turn on the ECS deployment circuit breaker with rollback and notify on failure",
      "Enable `deploymentCircuitBreaker {enable, rollback}` on every service in the `ecs-service` module; the workflow waits for "
      "service stability, marks the run failed when ECS rolls back, and notifies on-call. Done when: tasks failing health checks for 5 "
      "minutes return the service to the previous task definition and the run is failed (P1-S06-AC4).",
      4, acs=[4], deps=["T02"]),
    t("OPS", "Protect production deploys with the release-approver team and write a deploy audit event",
      "GitHub environment `production` with required reviewers = the release-approver team only; each deploy writes an audit event "
      "(approver, SHA, time, environment) as a JSON object to the log-archive Object Lock bucket and to CloudWatch Logs. Done when: an "
      "approval from outside the team does not count and the event exists for every deploy (P1-S06-AC5).",
      4, acs=[5], deps=["T02"]),
    t("SEC", "Review the deploy pipeline identity, pinning and approvals",
      "Verifies CTL-64 (CI/CD identity and protected deployments), CTL-63 (dependency and action pinning) and CTL-62 (deploy by digest). "
      "Checks the OIDC trust conditions against fork PRs and `pull_request_target`, and that no long-lived keys exist. Done when: "
      "findings closed (P1-S06-AC1, AC5).",
      3, acs=[1, 5], deps=["T05"]),
    t("DOC", "Write the deploy, migration-gate and rollback runbook",
      "`docs/operations/runbooks/deploy.md`: the pipeline stages, the expand/contract gate and its 7-day rule, what an automatic rollback "
      "looks like and what to do next, and who approves production. Done when: reviewed by the release approvers (P1-S06-AC3, AC4, AC5).",
      2, acs=[3, 4, 5], deps=["T05"], agent=OPS_AGENT),
    qa("Automate the delivery pipeline acceptance tests",
       "`apps/backend/tests/unit/test_migration_gate.py` for the gate (contract refused before 7 days, accepted after, failure stops the "
       "deploy) and workflow tests in a sandbox repository fork: fork PR cannot assume the role and GitHub secrets hold no AWS key (AC1); "
       "a merge to `dev` runs the Phase 1 checks, pushes one SHA-tagged image and deploys (AC2); gate behaviour (AC3); an intentionally "
       "unhealthy task definition rolls back and the run fails with a notification (AC4); a non-member approval does not count and the "
       "audit event is written (AC5). Done when: all pass.",
       8, deps=["T03", "T04", "T06"]),
)

story(
    "P1-S07",
    t("OPS", "Store platform secrets in Secrets Manager and give each process its own task role",
      "Secrets per environment and process in AWS Secrets Manager, referenced by ARN in the task definitions' `secrets` blocks; "
      "separate task roles for api, gateway, worker, scheduler and migrate, each allowed `GetSecretValue` only on its own ARNs (the "
      "worker cannot read the gateway's webhook signing secrets); non-secret configuration in SSM Parameter Store. Done when: values "
      "reach the process as environment variables and appear neither in the task definition JSON nor in logs (P1-S07-AC1), and IAM "
      "denies the worker the gateway secrets (P1-S07-AC2).",
      6, acs=[1, 2], deps=["P1-S03-T03"]),
    t("OPS", "Rotate database role passwords every 90 days without failed readiness",
      "Rotation job (Secrets Manager rotation function or a scheduled pipeline step) that sets a new SCRAM verifier for each runtime "
      "role (as `scripts/db_role_passwords.py` does in Phase 1), updates the secret, rolls the ECS services, and expires the old "
      "password within 1 hour. Interval 90 days (Proposed). Done when: new connections use the new password, the old one fails within 1 "
      "hour and no `/readyz` fails during rotation (P1-S07-AC3).",
      8, acs=[3], deps=["T01", "P1-S08-T02"]),
    t("OPS", "Fail CI when a configuration variable is missing from `.env.example`",
      "`scripts/check_env_example.py` run in `.github/workflows/ci.yml`: compares the fields of the pydantic settings classes "
      "(`apps/backend/src/clinic/config.py` and the per-process classes of backend LLD 6.11) and the web apps' env usage with the root "
      "`.env.example`, `apps/web/.env.example` and `apps/site/.env.example`; fails on a missing variable or a value present. Done when: "
      "P1-S07-AC4 holds on a test PR.",
      3, acs=[4]),
    t("SEC", "Review secret handling in images, task definitions and logs",
      "Run a secret scan of the built image layers and the rendered task definitions, check the log redaction list "
      "(`apps/backend/src/clinic/observability.py:23-36`) covers the new secret names, and simulate IAM access across process roles. "
      "Verifies CTL-40 (secrets management) and CTL-41 (key management). Done when: no secret value is found (P1-S07-AC1, AC2).",
      3, acs=[1, 2], deps=["T01"]),
    t("DOC", "Update `.env.example` and write the secrets rotation runbook",
      "List every platform variable from backend LLD 11.2 in the root `.env.example` with a comment and no value; write "
      "`docs/operations/runbooks/secrets-rotation.md` (scheduled and emergency rotation, rollback). Done when: the CI check passes and "
      "the runbook is reviewed (P1-S07-AC3, AC4).",
      2, acs=[3, 4], deps=["T02", "T03"], agent=OPS_AGENT),
    qa("Automate the secrets and configuration acceptance tests",
       "`infrastructure/tests/test_secrets.py`: secret scan of the image and the task definition JSON, and a CloudWatch Logs search for "
       "known test secret values (AC1); IAM policy simulation of the worker role against the gateway secret ARNs (AC2); staging rotation "
       "drill asserting new connections, old password failure within 1 hour and green readiness throughout (AC3); a fixture PR adding a "
       "setting without `.env.example` fails CI (AC4). Done when: all pass.",
       6, deps=["T04", "T05"]),
)

story(
    "P1-S08",
    t("OPS", "Create the Mumbai Supabase projects with PrivateLink, SSL enforcement and the Data API off",
      "Create dev, staging and prod Supabase projects in `ap-south-1` (Postgres 17; Team plan or above for AWS PrivateLink; production "
      "plan per the ADR-203 re-check), Data API off as in Phase 1 (D-17), SSL enforced, network restrictions set; a PrivateLink "
      "interface endpoint in each VPC's private subnets; connection secrets in Secrets Manager. Done when: ECS tasks reach the pooler "
      "over PrivateLink (P1-S08-AC3).",
      6, acs=[3], deps=["P1-S07-T01", "P1-S02-T02"]),
    t("DB", "Bootstrap roles on each Mumbai project and keep personal data out of Supabase platform logs",
      "Run `infrastructure/db/bootstrap.sql` on each project (roles `clinic_migrator`, `clinic_app`, `clinic_test_app` with `NOSUPERUSER "
      "NOBYPASSRLS` and a 10 s `statement_timeout` for the app roles, `bootstrap.sql:16,33`), set `log_statement = 'none'` for app and "
      "migrator roles, confirm pgaudit is not enabled on tables holding personal data, and build the schema with Alembic to head 0003 "
      "(data LLD 4.8 step M0). Done when: the role-attribute query matches P1-S08-AC1 and the role settings match P1-S08-AC4.",
      4, acs=[1, 4], deps=["T01"]),
    t("DB", "Write the move script and the shared fingerprint helper",
      "`apps/backend/migrations/tenant/fingerprint.py` (data LLD 4.3: per-table row count and ordered SHA-256 of every Phase 1 column, "
      "fixed session settings for `TimeZone`, `DateStyle`, `bytea_output`; range hashing above about one million rows) and "
      "`apps/backend/scripts/db_move.py` with `fingerprint` and `compare` commands, used for steps M2-M6 of data LLD 4.8 (freeze, "
      "fingerprint Paris, `pg_dump --data-only`, `pg_restore --single-transaction`, verify sequences, grants and the catalog query). "
      "Reports print counts and hashes only. Done when: a rehearsal on a scratch project gives equal counts and hashes and the run log "
      "is saved (P1-S08-AC2).",
      12, acs=[2], deps=["T02"]),
    t("DB", "Configure application connections for the Mumbai pooler",
      "In `apps/backend/src/clinic/db/session.py` (moving to `shared/db/` in backend LLD 6.10): PrivateLink host, `DB_STATEMENT_CACHE_SIZE` "
      "with asyncpg's statement cache off behind a transaction pooler, a short dedicated connect timeout for the `/readyz` probe so it "
      "stays within its 5 s budget, and the Phase 1 bounds kept (`hide_parameters=True`, timeouts). Done when: 100 cold connections "
      "have connect p95 under 500 ms (Proposed) and `/readyz` passes (P1-S08-AC3).",
      4, acs=[3], deps=["T01"]),
    t("OPS", "Reject SQL built by string formatting in CI",
      "Enable ruff rule `S608` and add a Semgrep rule (new tool, needs approval) in `.github/workflows/ci.yml` that fails on SQL text "
      "built with f-strings, `%`, `.format()` or concatenation in `apps/backend/src` and `apps/backend/scripts`; identifiers from "
      "constant tuples in migrations are allowed by an explicit allow-list (data LLD rule M-14). Done when: a fixture with an f-string "
      "query fails the build (P1-S08-AC4).",
      3, acs=[4]),
    t("DB", "Script the rollback to Paris and the recorded deletion of the Paris project",
      "Rollback step for data LLD 4.8: reset `default_transaction_read_only` on Paris, point configuration back, restart, target 15 "
      "minutes; Paris kept read-only for at least 14 days (the LLD keeps 30). Deletion only after the owner's written approval, recorded "
      "in `docs/tracking/decision-log.md`. Done when: a rehearsed rollback returns the application to Paris within 15 minutes with Paris "
      "unchanged (P1-S08-AC5) and the deletion checklist requires the decision-log entry (P1-S08-AC6).",
      3, acs=[5, 6], deps=["T03"]),
    t("SEC", "Review the database move for residency and personal-data exposure",
      "Verifies CTL-42 (residency and data minimisation), CTL-23 (parameterised SQL, no personal data in database metadata) and CTL-38 "
      "(encryption at rest). Checks the dump file stays on an encrypted operator disk and is deleted with the Paris project, and that no "
      "personal data reaches Supabase's EU-stored logs. Done when: findings closed (P1-S08-AC2, AC4).",
      3, acs=[2, 4], deps=["T03", "T05"]),
    t("DOC", "Write the Paris to Mumbai move runbook with PowerShell commands",
      "`docs/operations/runbooks/db-move-paris-to-mumbai.md`: steps M0-M8 from data LLD 4.8 with owners, expected durations, checks, "
      "the rollback path and the deletion approval. Done when: used unchanged in the M1 rehearsal (P1-S08-AC2, AC5, AC6).",
      2, acs=[2, 5, 6], deps=["T06"], agent=DB_AGENT),
    qa("Automate the database move acceptance tests",
       "`apps/backend/tests/integration/test_db_move.py` and staging scripts: role attributes and timeouts on each project (AC1); "
       "rehearsal of M3-M6 against a scratch project with fingerprint equality and the saved run log (AC2); `apps/backend/scripts/"
       "connect_probe.py` opening 100 cold connections over PrivateLink, asserting p95 < 500 ms and a passing `/readyz` (AC3); role "
       "settings check plus the CI negative fixture (AC4); timed rollback rehearsal under 15 minutes with an unchanged Paris fingerprint "
       "(AC5); a check that the deletion step refuses without the decision-log entry (AC6). Done when: all pass.",
       8, deps=["T04", "T07"]),
)

story(
    "P1-S09",
    t("OPS", "Enable point-in-time recovery on the staging and prod projects",
      "Turn on Supabase PITR for staging and prod (about $100-$400 a month for 7-28 days; it stops daily backups and restores cause "
      "downtime, design brief section 11) and record the chosen window. Done when: PITR is active on both projects (P1-S09-AC1).",
      2, acs=[1], deps=["P1-S08-T01"]),
    t("OPS", "Write nightly KMS-encrypted logical dumps replicated to Hyderabad and page on failure",
      "Scheduled ECS task in prod (`infrastructure/terraform/modules/backup/`): `pg_dump` of each production database to an S3 bucket "
      "in `ap-south-1` with SSE-KMS, cross-Region replication with replication time control to `ap-south-2`, lifecycle of 35 days "
      "(Proposed); a failed dump or replication pages on-call. Done when: each object replicates within 15 minutes and is kept 35 days "
      "(P1-S09-AC2).",
      8, acs=[2], deps=["T01", "P1-S03-T03"]),
    t("OPS", "Version and replicate the document buckets to Hyderabad",
      "Versioning and cross-Region replication to `ap-south-2` on the document buckets (ADR-211), with noncurrent-version retention "
      "matching the documents' retention window. Done when: a deleted object can be restored from its previous version (P1-S09-AC3).",
      3, acs=[3], deps=["T02"]),
    t("OPS", "Restrict backup buckets to the backup role and audit every denied read",
      "Bucket policies that allow reads only by the backup and restore roles; CloudTrail data events on the backup buckets and an alarm "
      "on `AccessDenied` from other principals. Done when: another principal's read is denied and audited (P1-S09-AC5).",
      3, acs=[5], deps=["T02"]),
    t("DB", "Script the quarterly restore drill with RPO and RTO measurement",
      "`apps/backend/scripts/restore_drill.py`: restores staging by PITR to a time 10 minutes ago and compares row counts and the last "
      "10 `audit_log` rows with the source at that time; restores the latest logical dump into a scratch database to measure region-loss "
      "RPO and RTO; writes results and the downtime caused to `docs/operations/dr-log.md`; opens a Sev 3 ticket with an owner when RPO "
      "exceeds 5 minutes or RTO 4 hours. Done when: P1-S09-AC1 and AC4 hold in the first drill, reported honestly.",
      8, acs=[1, 4], deps=["T01", "T02"]),
    t("SEC", "Review backup encryption, access and residency",
      "Verifies CTL-68 (backup, restore and disaster recovery), CTL-38 (encryption at rest) and CTL-41 (key management): backups stay in "
      "India (`ap-south-1`, `ap-south-2`), KMS key policies are least privilege. Done when: findings closed (P1-S09-AC2, AC5).",
      2, acs=[2, 5], deps=["T04"]),
    t("DOC", "Write the backup and restore runbook",
      "`docs/operations/runbooks/backup-restore.md`: PITR restore, logical-dump restore, document version restore, drill schedule and "
      "how results go to the DR log. Done when: followed in the first drill (P1-S09-AC3, AC4).",
      2, acs=[3, 4], deps=["T05"], agent=OPS_AGENT),
    qa("Automate the backup and restore acceptance tests",
       "`infrastructure/tests/test_backups.py` plus the drill script in staging: PITR restore and comparison report (AC1); replication "
       "status and lifecycle check, and a simulated dump failure pages on-call (AC2); delete a test document and restore its previous "
       "version (AC3); drill writes RPO and RTO to the DR log and a forced threshold breach opens a Sev 3 ticket (AC4); IAM simulation and "
       "a real denied read appearing in CloudTrail with an alarm (AC5). Done when: all pass.",
       6, deps=["T05", "T06"]),
)

story(
    "P1-S10",
    t("DOC", "Write the region-loss runbook with owners and expected durations",
      "`docs/operations/runbooks/dr-region-loss.md`: each step with owner and expected duration (Terraform for `ap-south-2`, database "
      "restore from the latest replicated dump, Secrets, ECS, DNS switch approval, provider webhook hostnames that move with DNS for "
      "Meta, Razorpay, ABDM and HIS vendors, Cognito replica limits), and the advance quota requests for SQS FIFO and EventBridge "
      "Scheduler in the opt-in Region. Done when: P1-S10-AC1 holds in the game day.",
      6, acs=[1], agent=OPS_AGENT),
    t("OPS", "Build the Hyderabad environment from code and the latest replicated backup",
      "`infrastructure/terraform/envs/dr/` (Region `ap-south-2`) for network, ECS, ALB, queues and secrets, plus a restore target for "
      "the database (a Supabase project in `ap-south-2` if offered, otherwise RDS PostgreSQL there; which one is Not verified) loaded "
      "from the replicated dump. Done when: api, gateway, worker and scheduler pass `/readyz` in `ap-south-2` (P1-S10-AC2).",
      12, acs=[2], deps=["P1-S05-T02", "P1-S09-T02"]),
    t("OPS", "Add DNS failover records that switch only after an operator approves",
      "Route 53 health checks for the primary ALB and failover records for the API and web app hosts, switched by an operator-run "
      "pipeline step (or Route 53 Application Recovery Controller routing controls) rather than automatic failover, so traffic never "
      "flaps. Done when: failing primary health checks do not move traffic until the approval is given (P1-S10-AC3).",
      6, acs=[3], deps=["T02"]),
    t("OPS", "Prepare the game-day harness: timing log, synthetic booking and review template",
      "`scripts/dr/game_day.py`: records the start and end of each runbook step, runs a synthetic tenant booking and cancellation through "
      "the staff API in `ap-south-2`, and creates the review document with a 5-working-day due date and one ticket per gap. Done when: "
      "P1-S10-AC2 and AC4 can be evidenced from its output.",
      4, acs=[2, 4], deps=["T02"]),
    t("SEC", "Review the DR environment for residency and access",
      "Verifies CTL-68 (disaster recovery) and CTL-42 (residency: all restored data stays in India) and that DR roles and secrets follow "
      "the same least-privilege rules as production. Done when: findings closed (P1-S10-AC2).",
      2, acs=[2], deps=["T02"], agent=SEC_AGENT),
    qa("Automate the disaster-recovery rehearsal checks",
       "Game-day checks in `infrastructure/tests/test_dr.py`: the run log shows every runbook step with time (AC1); readiness of the four "
       "processes in `ap-south-2` and a completed synthetic booking and cancellation within 4 hours of start (AC2); in staging, failing "
       "the primary health check leaves DNS unchanged until approval (AC3); the review exists within 5 working days and each gap has a "
       "ticket with an owner and a runbook change (AC4). Done when: all pass on the first game day.",
       8, deps=["T03", "T04"]),
)
