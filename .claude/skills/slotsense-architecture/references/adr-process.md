# ADR process, template and the fixed list

## Numbering and status

- Phase 1 decisions are `D-01`... in `docs/tracking/decision-log.md`. Do not renumber or rewrite them;
  reference them (for example D-16: no patient identity sent to the LLM; D-17/D-20: schemas and roles).
- Phase 2 decisions are `ADR-201` upward. `ADR-201` to `ADR-229` are the fixed list from the
  coordinator's brief; `ADR-230` to `ADR-232` were added in the HLD (below). New ones continue from
  `ADR-233`, in the order they are written; check the HLD's highest id before you take one.
- Status: **Proposed** (written, not approved), **Decided** (approved by the user), **Open** (options
  known, decision pending, for example after a spike), **Superseded by ADR-2NN**.
- An ADR lives in the HLD's ADR section with `id="ADR-2NN"` so other documents can link to it.

## Template

```markdown
### ADR-2NN <decision as a short statement>
Status: Proposed | Decided (date, by) | Open | Superseded by ADR-2NN
Context: the problem, forces and constraints (NFRs, compliance, cost, team), with evidence
  (repo file:line, research note and its URL).
Options:
  1. <option> - pros, cons, cost, risk
  2. <option> - pros, cons, cost, risk
  (3. do nothing / defer)
Decision: what we do, and the boundary of the decision.
Consequences: what becomes easier, what becomes harder, follow-up work (stories/tasks),
  what would make us revisit it.
Compliance and security: OWASP / ASVS / DPDP / CERT-In items affected.
Not verified: anything the decision rests on that was not verified, and how to verify it.
```

## The list (ADR-201 to ADR-229 from the coordinator's brief; ADR-230 to ADR-232 from the HLD, 12 December 2026)

| ID | Decision | Status |
|---|---|---|
| ADR-201 | Modular monolith with separate process types (api, gateway, worker, scheduler, voice-agent), not microservices | Proposed |
| ADR-202 | AWS `ap-south-1` primary, `ap-south-2` DR; multi-account AWS Organizations; ECS Fargate for app processes, EC2 for LiveKit media | Decided (cloud by user), details Proposed |
| ADR-203 | Supabase Postgres in `ap-south-1`; new projects per environment; dev moves too; dedicated projects for silo tenants | Decided by user (re-check flagged: EU platform logs) |
| ADR-204 | Pooled multi-tenancy: `tenant_id` on every tenant table, FORCE RLS, app role owns nothing and has no BYPASSRLS, `SET LOCAL app.tenant_id` per transaction, tenant resolved only from session or channel identity | Proposed |
| ADR-205 | Bridge/silo option: tenant catalog routes a tenant to a dedicated database (and KMS key) without code changes | Proposed |
| ADR-206 | Staff identity on Amazon Cognito; authorization in our DB; backend is the OIDC client and keeps server-side sessions (cookie + CSRF); separate pool for platform operators | Decided (Cognito by user), details Proposed |
| ADR-207 | Patients never get Cognito accounts: identity from the verified channel plus OTP for sensitive actions, plus two identifiers (name + DOB) per NABH | Proposed |
| ADR-208 | Transactional outbox in Postgres + Amazon SQS (standard; FIFO where per-entity order matters) + DLQs; scheduler leader via advisory lock (replaces the BRD's procrastinate suggestion) | Proposed |
| ADR-209 | Inbound webhooks: verify signature, write `webhook_inbox` with a unique provider event id, ack fast, process async, idempotent handlers | Proposed |
| ADR-210 | ElastiCache (Valkey) for per-tenant rate limits and short-lived locks; Postgres stays the system of record | Proposed |
| ADR-211 | Documents in S3 `ap-south-1` with SSE-KMS, tenant-prefixed keys, malware scan on upload, short-lived presigned URLs after OTP/authorization | Proposed |
| ADR-212 | Secrets Manager for platform secrets; tenant integration credentials envelope-encrypted with KMS in Postgres; per-tenant KMS key; HMAC blind index for searchable identifiers | Proposed |
| ADR-213 | Vertex AI `asia-south1` via workload identity federation; caching off, `store=false`, no Google Search grounding on patient flows; SZPT where in-India processing must be guaranteed | Proposed |
| ADR-214 | LangGraph supervisor with specialist subgraphs in-process; Postgres checkpointer; interrupts for human-in-the-loop; deterministic guard nodes around every LLM call | Proposed |
| ADR-215 | Retrieval on pgvector `halfvec` + Postgres FTS with reciprocal-rank fusion; RLS on chunks; prices/slots/fees only from SQL tools | Proposed |
| ADR-216 | Langfuse self-hosted in AWS Mumbai; Presidio redaction before traces; prompts versioned in repo with per-tenant rollout | Proposed |
| ADR-217 | Self-hosted LiveKit in Mumbai with Indian SIP trunks; default Indian STT/TTS + `gemini-3.5-flash-lite` text turns; Gemini Live only after a residency sign-off | Proposed |
| ADR-218 | Payments through each hospital's own gateway account; confirmation only by verified webhook; daily reconciliation; no funds held | Proposed |
| ADR-219 | SaaS billing: in-house metering ledger and rating; invoice engine build vs buy (recommendation: Zoho Billing behind an interface) after a spike | Open |
| ADR-220 | Integration hub: per-tenant connector config; FHIR R4 NRCeS profiles; HL7 v2 through Open Integration Engine; idempotency keys, DLQ, replay; HIS is master for slots and bills by default | Proposed |
| ADR-221 | Four Next.js apps sharing a design-system package; same-origin BFF; strict CSP; no third-party runtime requests | Proposed |
| ADR-222 | REST under `/v1`, OpenAPI 3.1 from FastAPI, RFC 9457 problem details, cursor pagination, `Idempotency-Key` on creating/money/booking POSTs, ETag/If-Match, per-tenant rate-limit headers | Proposed |
| ADR-223 | OpenTelemetry SDK -> ADOT collector -> CloudWatch (no X-Ray SDK); logs 365 days in `ap-south-1`; audit and security logs archived to S3 Object Lock | Proposed |
| ADR-224 | Terraform (S3 state with locking); GitHub Actions deploys through OIDC roles; ECS rolling or blue/green with automatic rollback; Alembic as a gated pre-deploy job, expand/contract only | Proposed |
| ADR-225 | Tamper-evident audit log: per-tenant hash chain, daily anchor to S3 Object Lock; platform-operator access audited and visible to the tenant | Proposed |
| ADR-226 | Analytics on a read replica (if available) with materialized views refreshed by the scheduler; RLS-safe access via security-invoker views or tenant-filtered functions | Proposed |
| ADR-227 | Entitlements and feature switches in-house (plan -> features -> limits), checked in the service layer and mirrored in the UI; no third-party flag service | Proposed |
| ADR-228 | Data residency: all personal data, logs, backups, traces and LLM processing in India; no foreign processor receives patient data; status page carries no personal data | Proposed |
| ADR-229 | UUIDv7 primary keys for new tables (Python 3.14 `uuid.uuid7()`), existing keys kept; money as integer paise; `timestamptz` UTC, tenant time zone for display and scheduling | Proposed |
| ADR-230 | Embeddings: `text-embedding-005` for English text without personal data until April 2027; a self-hosted multilingual model in Mumbai for everything else (changes the BRD) | Proposed (HLD) |
| ADR-231 | WhatsApp as a Meta Tech Provider through Embedded Signup v4; each hospital's own account and number, billed in INR | Proposed (HLD) |
| ADR-232 | ABDM: one SlotSense AI client serving many facilities, linked by Bridge ID and routed by `X-HIP-ID` | Proposed (HLD) |

The research corrections in [fixed-decisions.md](fixed-decisions.md) override wording above where they
differ (ADR-213 SZPT, ADR-217 default pipeline, ADR-223 no X-Ray SDK and no Managed Grafana in India).
