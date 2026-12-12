# Entitlements, quotas, metering and per-tenant settings

Decision: ADR-227 (in-house; plan -> features -> limits; checked in the service layer; mirrored in the UI;
no third-party flag service). The `platform` context owns it. Plans are Clinic, Hospital and Hospital chain
(BRD); the backlog's epic fields "plans", "metered" and "tenant settings" say what each feature needs.

## Model

| Concept | Meaning | Where |
|---|---|---|
| Plan | Bundle of features and default limits | `platform` schema |
| Feature | Boolean capability (for example WhatsApp channel, ABDM, HL7 connector) | plan, plus per-tenant add-ons |
| Limit | Number per period (for example included messages per month, branches, AI turns) | plan default, per-tenant override by contract |
| Feature switch | Operational on/off per tenant (for example AI kill switch, P6) | tenant settings, audited |
| Tenant setting | Configuration with branch overrides, validated by a schema | tenant and branch rows |

## Rules

1. **Check before doing the work**, in the service method that does it, not in the router or the UI:
   entitlement first, then quota, then the action. Workers check again when they run (a plan can change
   between enqueue and run).
2. **Allowances versus safety quotas** (LLD 7.2). Usage allowances (WhatsApp conversations, voice minutes,
   AI turns inside the plan) are metered and billed as overage; they never block a patient in the middle
   of a conversation. Only hard safety quotas (OTP sends, exports, AI budgets per minute or day,
   `NFR-AI-4`) refuse the call. Consume a safety quota atomically: an atomic Valkey token bucket for
   short windows (ADR-210), or a conditional update in the same transaction as the action
   (`UPDATE ... SET used = used + :n WHERE ... AND used + :n <= limit_value RETURNING used`). Never
   read-then-write.
3. **Metering is append-only and idempotent.** A billable action adds a usage event to the tenant's outbox
   in the same transaction as the action; the `metering` queue's worker copies it to
   `platform.usage_events` on the shared cluster keyed by the event id, so retries never double-count and
   dedicated-database tenants take the same path (no transaction spans two clusters, LLD 2.7, 8.4).
   Billing reads the ledger, never logs or metrics (`NFR-COST-1`: invoiced quantities equal the ledger).
4. **Errors are explicit and distinct.** Not entitled: 403 (LLD code `ENTITLEMENT_REQUIRED`; the backlog's
   criteria, for example `E01-S02-AC5`, say `feature_not_in_plan`: the code string is an open conflict, so
   ask before implementing and assert whatever the decided catalogue says). Safety quota exhausted: 429
   `QUOTA_EXCEEDED` with `Retry-After`. Never reuse `FORBIDDEN` for "your plan does not include this".
5. **The UI mirrors, the server decides.** The BFF reads the tenant's entitlements to hide or disable
   features and explain why; the API still refuses the call.
6. **Downgrades never delete data.** Features above the new plan become read-only or hidden; data follows
   retention rules (Proposed: confirm per feature with the product owner).
7. **Every change to plan, limits, switches and settings is audit-logged** with actor, before and after.
8. **Per-tenant settings are data, not code.** Validate them on write with a schema; read them through a
   cached, tenant-keyed accessor; the `tenant.settings_changed` and `tenant.entitlements_changed` events
   drop cached copies in every process (LLD 8.2). The AI kill switch must take effect within 60 s
   (`NFR-AI-4`, Proposed), which bounds any cache TTL on it.

## Noisy neighbours

- Per-tenant rate limits on every expensive path: AI turns, outbound messages, exports, searches,
  connector syncs (ADR-210).
- Per-tenant concurrency caps on worker handlers that call slow providers; a slow HIS for one tenant must
  not exhaust the worker pool for others.
- SQS FIFO group ids include the tenant; standard queues use per-tenant in-flight caps in the consumer.
- Large tenants can move to a dedicated database (ADR-205) without code changes.
