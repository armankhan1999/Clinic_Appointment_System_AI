# Decisions not to re-open without the user

These come from the user (coordinator's brief section 1, 12 December 2026) or from research verified on
12 December 2026 (brief section 11; full notes with URLs in the research files below). Do not design
around them or reverse them. If new evidence contradicts one, stop and raise it with the user.

## User decisions (binding)

| Decision | Consequence |
|---|---|
| Cloud: AWS Mumbai `ap-south-1`; DR in Hyderabad `ap-south-2` | No other cloud for compute; DR runbook targets Hyderabad |
| Database: Supabase Postgres moved to Mumbai `ap-south-1`; dedicated Supabase projects for chains that buy the dedicated option | The Paris dev project (5.0-5.25 s connect, breaking the 5 s readiness probe) is replaced, not patched |
| Staff identity: Amazon Cognito (pool in `ap-south-1`) for sign-in, MFA and per-chain SAML/OIDC SSO; tenants, memberships, roles and sessions stay in our database | Replaces the BRD's "Supabase Auth SAML SSO, tenant id in app_metadata" wording |
| Phase 2 docs, agents, skills and CLAUDE.md committed to `dev`; no push | Never commit to, merge into or push `main` |
| Product name: "SlotSense AI" only, never "by DynPro" | Applies to every screen and document |

## Architecture principles carried from Phase 1 (do not regress)

- The database decides slots, prices, fees and identity; the model never does (`hld-lld.md` A5.1).
- Safety by construction: emergency detection before the model, write tools only stage, the patient
  confirms with a single-use button, identity from the session not from model output (`hld-lld.md` A5.2).
- No patient names or phone numbers sent to the LLM (D-16), no chat text in the database or logs.
- Side effects to patients go through the transactional outbox (`hld-lld.md` B7.2).
- Least-privilege database roles: a migrator that owns tables and app roles with DML only, none with
  BYPASSRLS (`infrastructure/db/bootstrap.sql:9-20`, D-17, D-20).

## Research corrections (override older wording)

| Fact | Design consequence | Source |
|---|---|---|
| India in-region processing on Vertex is guaranteed only with Single Zone Provisioned Throughput (SZPT); PayGo, regular PT, global endpoint and Live API carry no India guarantee | Patient flows use the `asia-south1` regional endpoint; production tenants needing the guarantee run on SZPT (procurement item) | cloud-aws-vertex.md Q7; https://docs.cloud.google.com/gemini/platform/resources/supported-capabilities |
| Gemini 2.5 models list a retirement date of 20 Oct 2026 | Use 3.5-series models only | https://docs.cloud.google.com/gemini/platform/models/model-versions |
| Only `text-embedding-005` (English/code, retiring 1 Apr 2027) has an India commitment | Gemini embeddings only for documents without personal data; self-hosted multilingual embeddings in Mumbai for sensitive text (Proposed) | https://docs.cloud.google.com/gemini/platform/resources/data-residency |
| Gemini Live API has no India guarantee | Voice default: Indian STT/TTS + `gemini-3.5-flash-lite` text turns | same pages |
| Fargate is awsvpc-only; LiveKit needs host networking | LiveKit on EC2 | https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task_definition_parameters.html |
| X-Ray SDK/daemon in maintenance mode since 25 Feb 2026; Managed Grafana not in Mumbai or Hyderabad | OpenTelemetry -> ADOT -> CloudWatch; dashboards in CloudWatch or self-hosted Grafana | https://docs.aws.amazon.com/xray/latest/devguide/xray-instrumenting-your-app.html, https://docs.aws.amazon.com/general/latest/gr/grafana-service.html |
| Supabase: no customer-managed keys; platform logs stored in the EU; 99.9% SLA only on Enterprise | Plain-Postgres portability; no personal data in SQL text; CMK tenants on RDS/Aurora; Enterprise for production SLA (cost item) | data-ai-infra.md section 1; https://supabase.com/legal/privacy-resources/data-residency-and-transfers-faq, https://supabase.com/sla |
| Cognito: revoked JWTs still verify offline; 1-hour fixed managed-login cookie; all app clients can write all attributes by default | Server-side sessions, never a bare JWT for staff; remove attribute write permissions | https://docs.aws.amazon.com/cognito/latest/developerguide/token-revocation.html |
| WhatsApp Embedded Signup v2/v3 deprecated 15 Oct 2026; INR billing deadline 31 Dec 2026 | Build on v4; INR migration is an onboarding checklist item | https://developers.facebook.com/docs/whatsapp/embedded-signup, https://developers.facebook.com/docs/whatsapp/pricing |
| Razorpay OAuth Technology Partner model | We never hold hospitals' API keys | https://razorpay.com/docs/partners/technology-partners/onboard-businesses/integrate-oauth/ |
| Security baseline editions: OWASP Top 10:2025, API Top 10 2023, LLM Top 10 2025, Agentic Top 10 2026, ASVS 5.0.0 | Map controls by these exact ids | https://top10.owasp.org/2025, https://asvs.owasp.org/ |
| DPDP Rules 2025 core duties from 13 May 2027; logs and data kept at least one year | E02 in R1; log retention at least one year | security-compliance-integrations.md section 6 |

Research files (12 December 2026): `phase 2/source/research/cloud-aws-vertex.md`, `data-ai-infra.md`,
`security-compliance-integrations.md`. The Phase 2 HLD and security architecture carry the same facts
with their URLs.

## Proposed design decisions in the LLD (build to them; the user decides them)

| Id | Decision (Proposed) | Source |
|---|---|---|
| FE-01 | CloudFront and the ALB route `/api/*` straight to FastAPI on each app's own host; the Next.js rewrite is for development only (`api/deps.py` `client_key` must then trust the ALB's `X-Forwarded-For`) | LLD 12.2 |
| FE-02 | Payments open the gateway's hosted page; no gateway script on our pages | LLD 12 |
| FE-03 | npm workspaces with packages `ui`, `api-client`, `schemas`, `i18n`, `config`; no Turborepo or Nx yet | LLD 12.4 |
| FE-04 | The browser holds only our session cookie; the backend keeps no Cognito token | LLD 12.8 |
| FE-04a | One Cognito app client for local staff plus one per chain IdP; minimal write attributes on every client; no tenant attribute in Cognito; federated users matched by provider and subject; passkeys then email OTP, no TOTP, no SMS MFA (matches backlog P3) | LLD 12.8 |
| FE-05 | No Next.js Server Actions for business writes | LLD 12 |
| BE-01 | API families by path: staff `/api/v1`, patient `/api/patient/v1`, ops `/api/ops/v1`, webhooks `/v1/<provider>` on the hooks host, internal `/internal/v1` | LLD 7.1 |
| BE-03 | Rate-limit class values (R, W, M, A, O, P, AI, X, S, H, I) are starting points | LLD 7.2 |
| BE-05 | Outbox relay fans events out to queues itself (no SNS) | LLD 8.3 |
| BE-06 | Scheduler with a Postgres leader and `job_runs`, not EventBridge Scheduler | LLD 8.5 |

## Cross-document conflicts (`phase 2/source/KNOWN-CONFLICTS.md` and later findings)

The backlog wins on behaviour, the HLD on architecture, the LLD on implementation detail. Open items an
engineer may hit:

- **Settled (backlog updated 12 December 2026): 404 for another tenant's object and for an out-of-scope
  branch's object** (`P2-S10-AC2`, `P3-S05-AC2`, `E13-S02-AC6`, `E19-S05-AC5`; LLD 7.2 agrees); 403 only
  when the role lacks the permission (`P3-S05-AC3`). Some agent files written earlier may still say 403
  for out-of-scope; the backlog wins.
- **Settled: the plan-gate error is 403 `FEATURE_NOT_IN_PLAN`** (LLD 6.5 and 11.1; `FeatureNotInPlan` in
  `shared/errors.py`). The backlog's `feature_not_in_plan` (`E01-S02-AC5`, `E01-S03-AC4`) is the same code.
- **Settled values (backlog, 12 December 2026)** that some LLD rows still contradict: patient OTP 6 digits,
  5 minutes, 3 wrong attempts per code, then a 15-minute block, at most 5 codes per number per hour
  (`P8-S03-AC2`; LLD 7.2 class O still says 5 attempts); patient session 30 minutes idle and 2 hours
  absolute (`P8-S03-AC3`; LLD 7.2 still says 15 minutes idle); staff MFA a passkey, or password plus email
  OTP, no TOTP and no SMS (`P3-S02-AC1`); step-up re-authentication window 5 minutes (`E15-S02-AC2`,
  `E21-S02-AC1`); operator access grant at most 2 hours, read-only by default (`P3-S08-AC2`, Proposed);
  dormant staff accounts suspended after 90 days (`P3-S07-AC4`, Proposed); voice reply p50 about 1.5 s,
  p95 at most 2.5 s (`NFR-PERF-4`). Build to the backlog values.
- **Missing tenant context.** LLD 2.4 (owner of RLS): `clinic.current_tenant_id()` raises SQLSTATE 42501.
  LLD 6.4 says an unset value reads as NULL and returns no rows. Section 2 owns the topic: follow it.
- **Log retention.** `NFR-PRIV-2` says 365 days; DPDP asks for at least one year from processing, and a
  year can have 366 days (`slotsense-devops-sre`). Raise with the compliance analyst; do not change alone.

## Open items that need the user (raise, do not decide)

- **ADR-203 re-check:** stay on Supabase with the EU platform-log mitigations, or move production to
  Amazon RDS/Aurora in Mumbai.
- **Supabase plan for production:** Team (from $599/month) plus HIPAA add-on is the floor; the 99.9% SLA
  needs Enterprise.
- **ADR-219:** invoice engine build vs buy (Zoho Billing recommended after a spike).
- **SZPT purchase** for in-India Gemini processing (term, minimum, lead time: Not verified).
- **Telephony provider:** Plivo or Vobiz (official LiveKit guides) vs Exotel or Tata (none); decide after a
  test call.
- **Embedding model** after `text-embedding-005` retires on 1 Apr 2027.
- **ABDM "one facility, one HRP" limit:** Not verified as current; may block hospitals that already use
  another HMIS.
