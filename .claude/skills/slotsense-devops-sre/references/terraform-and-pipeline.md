# Terraform, CI/CD and deployments

## Terraform layout (Proposed; P1 creates it)

```
infrastructure/terraform/
  modules/            # vpc, ecs-service, alb, cloudfront-waf, sqs-queue (with DLQ and alarms),
                      # kms-key, secret, valkey, s3-bucket (SSE-KMS, Object Lock option), livekit-ec2,
                      # observability (log groups, alarms, dashboards), github-oidc-role
  envs/
    dev/ staging/ prod/     # root modules: backend config, provider, module calls, tfvars without secrets
  global/                   # organisation, accounts, SCPs, shared-services (ECR, state buckets)
```

Rules:

- Pin Terraform and provider versions; commit `.terraform.lock.hcl`.
- `terraform fmt -check` and `terraform validate` in CI on every pull request; static checks (tool
  Proposed, for example tflint or checkov; ask before adding) fail the build on high findings.
- Variables never hold secrets; secrets are created empty by Terraform and set through a controlled
  process, or generated and stored in Secrets Manager without appearing in outputs.
- Every resource carries tags: `environment`, `service`, `owner`, `cost-center`, `data-classification`.
  Tags never contain personal data or tenant names.
- Destroys and replacements of stateful resources (databases, buckets, KMS keys, log groups) need explicit
  approval; use `prevent_destroy` on them.

## State

From the Terraform S3 backend docs (https://developer.hashicorp.com/terraform/language/backend/s3, fetched
12 December 2026 and re-checked in this session):

- State locking is opt-in: set `use_lockfile = true`.
- "DynamoDB-based locking is deprecated" and "will be removed in a future minor version".
- "It is highly recommended that you enable Bucket Versioning" on the state bucket.
- `encrypt` enables server-side encryption of state and lock files; `kms_key_id` selects the KMS key.

State buckets live in the shared-services account in `ap-south-1`, one key per environment and stack,
with access limited to the CI roles and break-glass administrators.

## GitHub Actions with OIDC

From GitHub's AWS OIDC guide
(https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws,
fetched 12 December 2026):

- The job needs `permissions: id-token: write`.
- Trust policy conditions: `token.actions.githubusercontent.com:aud` = `sts.amazonaws.com`, and
  `token.actions.githubusercontent.com:sub` pinned to the repository and either a branch
  (`repo:ORG/REPO:ref:refs/heads/BRANCH`) or an environment (`repo:ORG/REPO:environment:ENV`).
- Assume the role with `aws-actions/configure-aws-credentials` and `role-to-assume`.

Our rules: separate roles for plan (read-only) and apply (per environment); the apply role trusts only
`environment:<env>` subjects; GitHub environments `staging` and `prod` require reviewers. Existing CI pins
third-party actions to full commit SHAs with the version in a comment (`.github/workflows/ci.yml:48-49`);
keep doing that. Workflow `permissions` default to `contents: read` (`ci.yml:8-9`).

Branches: all work is on `dev`; nothing is merged into or pushed to `main`. Which branch or tag triggers a
deploy is decided in P1 with the user; until then deployments are manual workflow runs against a
protected environment.

## Image pipeline

1. Build one backend image per commit (all five process types share it; the command differs) and one image
   per Next.js app; multi-stage, non-root user, no build tools in the final stage.
2. Tag with the git SHA; push to ECR in shared-services; deploy by digest.
3. Scan the image and dependencies (CI already runs `pip_audit` and `npm audit` for both Next.js apps, `ci.yml:67-68`, `95-96`,
   `128-129`);
   produce an SBOM; sign the image. Tools Proposed (P7): ECR scanning or an open-source scanner, an SBOM
   generator, Sigstore cosign or AWS Signer. Not verified: which of these the user prefers; ask before
   adding.
4. Admission: deploy jobs verify the signature and refuse unsigned or critically vulnerable images.
   `NFR-SEC-4`: 0 unresolved critical or high findings at merge across SAST, dependency, secret, container
   and IaC scans; remediation within 7/30/90/180 days by severity (Proposed).
5. Open Integration Engine: build from the 4.7.0 source (Docker Hub images stop at 4.5.2), same scan, SBOM
   and signing.

## Deploying to ECS

ECS deployment circuit breaker (https://docs.aws.amazon.com/AmazonECS/latest/developerguide/deployment-circuit-breaker.html,
fetched 12 December 2026):

- With `deploymentCircuitBreaker={enable=true,rollback=true}`, a failed deployment rolls back to the most
  recent deployment in the `COMPLETED` state. If none is `COMPLETED`, the deployment stalls.
- It is supported only with the rolling update (`ECS`) deployment controller.
- Failures count in two stages: tasks not reaching `RUNNING`, then failed ELB, Cloud Map or container
  health checks. Default threshold type `BOUNDED_PERCENT` with value 50, clamped between 3 and 200.
- ECS emits `SERVICE_DEPLOYMENT_FAILED` events to EventBridge; alert on them.

Order of a release:

1. Pre-deploy job: `alembic upgrade head` against the environment (and every dedicated tenant database),
   with `lock_timeout`; stop if it fails. Migrations are expand-only, so the old code keeps working.
2. Deploy backend services (`gateway`, `worker`, `scheduler`, `api`), then the Next.js apps.
3. Health: `/healthz` for liveness, `/readyz` for readiness (`apps/backend/src/clinic/api/app.py:172-186`);
   the readiness timeout must exceed a cold database connect in that environment.
4. Post-deploy smoke tests and synthetic checks; watch error-budget burn for 30 minutes. `NFR-AVAIL-5`:
   error rate < 0.1% during a deploy, automatic rollback within 10 minutes of failed health checks
   (Proposed).
5. Rollback: redeploy the previous task definition (automatic on circuit-breaker failure). Contract
   migrations run only in a later release, after the code that needed the old shape is gone.

## Environments

| Env | Purpose | Data |
|---|---|---|
| dev | integration of `dev` branch work | synthetic seed only |
| staging | release candidate, performance and DR drills | synthetic, production-like volume |
| prod | tenants | real; access only through audited break-glass |

No production data is ever copied to dev or staging.
