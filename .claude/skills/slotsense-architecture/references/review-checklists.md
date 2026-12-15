# Design-review and change-impact checklists

Answer every line with Yes, No (with the fix) or N/A (with why). Cite the evidence: ADR, LLD anchor,
`file:line`, research note URL.

## Design review

### Fit and boundaries
- [ ] The work sits in one bounded context, or the cross-context interaction is a service interface or a
      domain event (no foreign ORM imports, no cross-context table access).
- [ ] It runs in the right process type (`api` answers fast; slow or external work goes to `worker` via
      the outbox; timers go to `scheduler`; webhooks land in `gateway`).
- [ ] It reuses `shared` (tenant context, errors, outbox, idempotency, crypto, clock) instead of a copy.
- [ ] No new infrastructure product when an existing one fits (Postgres, SQS, Valkey, S3). A new product
      or dependency needs an ADR and the user's approval.

### Tenancy (`slotsense-multitenancy`)
- [ ] Every new table has `tenant_id uuid not null`, FORCE RLS, an index leading with `tenant_id`.
- [ ] The tenant comes only from the session, channel identity or job payload.
- [ ] Caches, queue messages, S3 keys, vectors, checkpoints, logs and metrics carry the tenant.
- [ ] Plan entitlement and quota checks are in the service layer; metering events are emitted.
- [ ] A cross-tenant test is planned for every new read and write path.
- [ ] It works unchanged for a tenant routed to a dedicated database (ADR-205).

### Security and privacy (`slotsense-security`)
- [ ] Threats mapped (`TH-nn`) and controls named (`CTL-nn`): OWASP Top 10:2025, API Security Top 10 2023,
      LLM Top 10 2025 and Agentic Top 10 2026 where AI is involved, ASVS 5.0.0 level (L2; L3 for identity,
      payments, compliance).
- [ ] The threat model of every context the epic touches (`docs/security/threat-model/<context>.md`, plus
      `cross-cutting.md` for infrastructure, pipeline, sub-processor or operator changes) is updated and linked
      from the epic's design-review record (P7-S04-AC1; steps in `docs/security/threat-model/index.md`).
- [ ] Authentication and object-level authorization on every endpoint; function-level role checks.
- [ ] Personal data minimised; no personal data in SQL text, logs, URLs, traces, metric labels or errors.
- [ ] Secrets in Secrets Manager or KMS-encrypted in Postgres (ADR-212), never in code or env files in git.
- [ ] Data stays in India (ADR-228); any new processor goes to the sub-processor register.

### Data
- [ ] Schema follows `slotsense-database` (UUIDv7, `timestamptz`, paise, naming, CHECKs).
- [ ] Migration plan is expand, backfill, contract; reversible; lock-safe.
- [ ] Retention class, erasure path and audit for the new data are defined.
- [ ] Queries reviewed with EXPLAIN on realistic volume; no N+1; lists paginated by cursor.

### Failure modes and operations
- [ ] Every external call has a timeout, bounded retries with jittered backoff, a circuit breaker and a
      user-facing fallback.
- [ ] Every async handler is idempotent; poison messages land in a DLQ with an alarm and a replay path.
- [ ] What happens on partial failure (DB committed, provider call failed; provider succeeded, DB failed)?
- [ ] Metrics, logs and traces exist to see it working and failing; an alert and a runbook entry exist.
- [ ] Rollback: the deploy can be reverted without data loss; the migration does not block the rollback.

### Scale and cost
- [ ] Behaviour at 10x and 100x tenants, rows and messages; the noisy-neighbour case is bounded by per-tenant
      rate limits and quotas.
- [ ] Cost drivers named (LLM tokens, WhatsApp messages, SQS, storage, Supabase compute) and metered per tenant.
- [ ] NFR budgets met (staff API p95 < 300 ms reads / < 600 ms writes; chat p95 < 5 s; webhook ack within
      the provider limit).

### AI (when the change involves a model)
- [ ] AI drafts and suggests; a person approves anything sent to a patient (except the Phase 1 grounded
      booking flow with its Confirm gate). AI never decides money, identity, slots, tax or clinical matters.
- [ ] Emergency filter before and grounding check after every LLM call; Presidio redaction before the call
      and before tracing.
- [ ] Eval suite updated; model and prompt versions recorded; kill switch per tenant (`slotsense-ai-engineering`).

### Compliance (`slotsense-india-healthcare-compliance`)
- [ ] DPDP notice and consent, rights, retention and breach duties considered; CERT-In logging; ABDM,
      NABH, NMC, TPG, IRDAI, RBI, TRAI and Meta policy items checked with the compliance analyst.

## Change impact (any change to a public contract)

1. **What changes:** endpoint (method, path, request, response, status codes, error codes), event or
   queue message schema, table or column, env var, component props or routes.
2. **Who depends on it:** search callers (`apps/web/lib/api/*`, `apps/patient`, `apps/ops`, workers,
   tests, external clients such as HIS connectors and outbound webhook subscribers).
3. **Compatibility plan:** additive first (new field, new endpoint, new event version); old and new
   side by side for at least one release; removal is a separate, announced contract step.
4. **Data:** expand/contract steps and the backfill; what the old code does with new data, and the new
   code with old data.
5. **Rollout and rollback:** feature switch or entitlement gate, order of deploy (DB, backend, frontends),
   how to roll back each step.
6. **Docs:** LLD anchors, OpenAPI, `docs/api/*`, runbook, `.env.example`, the tracker.
7. **Tests:** contract tests for both versions, cross-tenant tests, migration tests.
