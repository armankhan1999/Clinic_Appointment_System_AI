# Tenant-scoped resources beyond the database

RLS protects Postgres rows. Every other place data goes must carry and enforce the tenant itself.

| Resource | Rule | Example |
|---|---|---|
| Valkey cache and locks (ADR-210) | Key starts with the tenant; TTL on every key; no personal data in values unless encrypted and necessary | `t:{tenant_id}:slots:{doctor_id}:{date}` |
| Rate limits | Token buckets keyed by class, tenant and principal; classes R, W, M, A, O, P, AI, X, S, H, I (LLD 7.2) | `rl:{tenant_id}:{class}:{subject}` (key format Proposed) |
| Live updates (SSE) | Valkey channel per tenant and topic; the API checks every topic against tenant, role and branch scope before the stream opens; events carry ids only (LLD 12.12) | `t:{tenant_id}:queue:{branch_id}` |
| SQS messages (ADR-208) | Envelope always has `tenant_id`, copied by the relay from `outbox_events.tenant_id`; the consumer opens a tenant unit of work from it; payloads carry ids only; anything over 256 KB goes to S3 under the tenant prefix with a pointer | `{"event_id", "type", "version", "tenant_id", "occurred_at", "aggregate", "request_id", "traceparent", "payload"}` (LLD 8.1) |
| FIFO ordering | `MessageGroupId` includes the tenant (or a tenant-owned id) and the entity, so one tenant cannot stall another | `agent-turns`: `tenant_id:conversation_id`; `erasure`: `tenant_id:rights_request_id` (LLD 8.4) |
| S3 documents (ADR-211) | Key prefix per tenant; no names, phones or clinical words in keys or tags; SSE-KMS; presigned URLs short-lived and issued only after authorization or OTP | `tenants/{tenant_id}/care/{document_id}` |
| KMS (ADR-212) | Per-tenant key (customer-managed for the dedicated option); tenant id in the encryption context (Proposed) | `EncryptionContext={"tenant_id": ...}` |
| Vectors and FTS (ADR-215) | Chunk tables carry `tenant_id` with RLS; queries also filter by tenant; large tenants get a partial or partitioned index | see `slotsense-database` |
| LangGraph checkpoints (ADR-214) | Thread key `tenant_id:conversation_id` in the `agent_state` schema; policy T4 compares the thread prefix with the tenant context (LLD 2.5) | `f"{tenant_id}:{conversation_id}"` |
| Langfuse traces (ADR-216) | Tenant id as trace metadata; Presidio masking before export; erasure job per tenant and person | `mask_otel_spans` hook |
| Logs | `tenant_id` and `request_id` bound in structlog context vars; never names, phones, chat or clinical text | `structlog.contextvars.bind_contextvars(tenant_id=...)` |
| Metrics | Tenant as a dimension only where needed and bounded; per-tenant usage comes from the metering ledger | Not verified: CloudWatch cost per distinct dimension value; check CloudWatch pricing before adding one |
| Idempotency keys | Unique per `(tenant_id, scope, key)`; scope is the actor plus method and route template, so two users cannot collide (LLD 6.6) | `on conflict (tenant_id, scope, key) do nothing` |
| Webhook inbox | Unique per `(provider, provider_event_id)`; the tenant is resolved from the verified routing key and stored on the row; the body is sealed with the tenant's data key; unroutable events go to `platform.unrouted_webhooks`, never to a default tenant (LLD 7.6) | `ON CONFLICT DO NOTHING` |
| Outbound webhooks | Endpoint and signing secret per tenant; payload contains only that tenant's data | |
| Messaging identities | Messages to a tenant's patients go only through that tenant's own WhatsApp number, SMS sender, email domain | |
| Exports, reports, renders | Generated inside a tenant transaction and stored under the tenant prefix | |
| AI context | Retrieval, memory and tool results come only from the current tenant; prompts never mix tenants | |

## Residency note for metadata

AWS treats resource identifiers, tags and similar metadata as not customer content and does not say where
it is processed, so keep personal data out of log-group names, S3 keys, tags and other metadata.
Source: https://aws.amazon.com/compliance/data-privacy-faq/ (cloud-aws-vertex.md Q4).

Supabase stores platform logs in the EU, so personal data must never appear in SQL text, identifiers or
`application_name`. Source: https://supabase.com/legal/privacy-resources/data-residency-and-transfers-faq
(data-ai-infra.md section 1b).

## Offboarding a tenant

Offboarding must reach every row of the table above: database rows (by tenant), S3 prefix, Valkey keys,
SQS messages in flight (let them drain or expire), vectors, checkpoints, Langfuse traces, KMS key
scheduling, outbound webhook endpoints, channel credentials. The `compliance` context owns the job; the
retention rules decide what must be kept and for how long.
