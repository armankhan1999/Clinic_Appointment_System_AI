# Secure coding checklist per layer

Tick each line that applies in a build or review. A line you cannot check is reported as Not verified,
not as Pass.

## FastAPI service (`apps/backend`; CTL-15, CTL-17, CTL-21, CTL-24, CTL-27)

- [ ] Every route depends on an authenticated principal (staff session, patient OTP session, signed
      webhook or service identity); no anonymous route except health, login, OTP start and webhooks.
- [ ] Tenant resolved by the dependency from the principal, set for the transaction (`SET LOCAL` or
      equivalent per ADR-204), never read from the request body or path.
- [ ] Role, branch or department scope and plan entitlement checked in the service, not only the router.
- [ ] Object lookups filter by `tenant_id` in SQL as well as RLS; a miss returns 404 for other tenants' IDs.
- [ ] Request models: `extra="forbid"`, max lengths, numeric ranges, enums, E.164 phones; no
      client-supplied `tenant_id`, `created_by`, `status`, `fee` or other server-owned fields (API3).
- [ ] Writes are idempotent where retried (Idempotency-Key header or natural key), and concurrent writes
      are safe (row lock or constraint, as booking does with `SELECT ... FOR UPDATE` and a partial unique index).
- [ ] CSRF token required on cookie-authenticated writes (`X-CSRF-Token`, `api/deps.py:18`).
- [ ] Rate limits on login, OTP, chat, search and export per client and per tenant (API4).
- [ ] Pagination with a server-side maximum on every list.
- [ ] Errors as RFC 9457 problem details with stable codes; no stack trace, SQL or upstream message.
- [ ] Responses with personal data send `Cache-Control: no-store`; security headers as in `api/app.py`.
- [ ] Logs: structured, with `request_id` and `tenant_id`; keys that carry personal data are in the
      redaction set (`observability.py:23`); new fields reviewed.
- [ ] Audit row for every create, update, delete and security event, in the same transaction as the change.
- [ ] Outbound HTTP: timeouts, retries with backoff and jitter, circuit breaker, host allowlist, TLS verify on.

## SQL and migrations (CTL-16, CTL-23, CTL-39)

- [ ] Bound parameters only; no f-strings with user values (migrations may format identifiers from
      constants only).
- [ ] New tenant table: `tenant_id uuid not null`, `ENABLE` and `FORCE ROW LEVEL SECURITY`, a policy on
      `tenant_id = (select current_setting(...))::uuid`, index leading with `tenant_id`, grants to the app
      role without ownership. Details: `slotsense-multitenancy`, `slotsense-database`.
- [ ] No `SECURITY DEFINER` function without a fixed `search_path` and a tenant check inside.
- [ ] Sensitive columns (ABHA number, document keys, provider tokens) encrypted at the application layer
      with the tenant's data key; never Aadhaar numbers at all.
- [ ] Nothing personal in SQL comments, identifiers or literal text: Supabase stores Postgres logs in the
      EU (https://supabase.com/legal/privacy-resources/data-residency-and-transfers-faq).
- [ ] Migration is reversible and does not lock hot tables for long (`slotsense-database`).

## Webhooks (WhatsApp, Razorpay, ABDM callbacks, HIS; CTL-28, CTL-29, CTL-30)

| Provider | Verify | Dedupe | Timing | Source |
|---|---|---|---|---|
| Meta WhatsApp | `X-Hub-Signature-256` = `sha256=` HMAC-SHA256 of the payload with the App Secret | Message or status ID; retries can duplicate | Retries up to 7 days; payloads up to 3 MB; respond 200 at once and process async | https://developers.facebook.com/docs/graph-api/webhooks/getting-started ; https://developers.facebook.com/docs/whatsapp/webhooks |
| WhatsApp Flows endpoint | RSA-2048 key per number; AES-GCM payload; also `X-Hub-Signature-256` | n/a | Aim under 1 s; return HTTP 421 on decrypt failure | https://developers.facebook.com/docs/whatsapp/flows/guides/implementingyourflowendpoint |
| Razorpay | `X-Razorpay-Signature` HMAC-SHA256 of the **raw** body with the webhook secret | `x-razorpay-event-id` | Respond within 5 s; retries for 24 h then the webhook is disabled; at-least-once, unordered | https://razorpay.com/docs/webhooks/validate-test/ ; https://razorpay.com/docs/webhooks/best-practices/ |
| ABDM gateway callbacks | Gateway bearer token and `X-HIP-ID` routing (NHA wrapper code); exact verification for V3 Not verified | `REQUEST-ID` | Response window Not verified | https://github.com/NHA-ABDM/ABDM-wrapper |

Rules: read the raw bytes, verify with `hmac.compare_digest` before parsing, resolve the tenant from the
verified account identifier (WABA or phone number ID, Razorpay account ID, HIP ID), insert into the inbox
table with a unique constraint on (provider, event ID), acknowledge within 2 s at p99 (NFR-PERF-5), then
process from the queue. Never trust the order of events; compare states.

## Files (reports, prescriptions, insurance documents, imports; CTL-55, CTL-56)

- [ ] Upload through presigned S3 URLs scoped to one key, short expiry, size limit, content-type allowlist;
      verify the real type server-side after upload.
- [ ] Keys are random and tenant-prefixed; no user-supplied file names in keys.
- [ ] Malware scanning on upload before a file is shown to staff or patients (ADR-211; the scanning tool
      is not chosen yet).
- [ ] Download only through an authorised endpoint that checks tenant, ownership and step-up (patient OTP),
      then a presigned URL valid 5 minutes (P8-S05-AC1, E08-S05-AC4, E11-S08-AC4);
      `Content-Disposition: attachment` for anything not rendered inline.
- [ ] CSV export: neutralise leading `=`, `+`, `-`, `@` (formula injection); exports are audited.

## Next.js apps (`apps/web`, `apps/patient`, `apps/site`; CTL-22)

- [ ] No secrets or provider tokens in client bundles; only `NEXT_PUBLIC_` values that are safe to publish.
- [ ] Session cookie `HttpOnly`, `Secure`, `SameSite=Lax` or stricter; BFF forwards CSRF.
- [ ] CSP without `unsafe-eval`; `frame-ancestors 'none'` except where a tenant embed is designed;
      `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy` (as `apps/web/next.config.ts`).
- [ ] Render user and model text as text; no `dangerouslySetInnerHTML` with untrusted content.
- [ ] Authorisation decided by the API; the UI hides actions only for usability.
- [ ] White-label tenant domains (P8): host header mapped to tenant server-side; unknown hosts rejected.

## Infrastructure as code (Terraform, GitHub Actions, AWS; CTL-38, CTL-40, CTL-41, CTL-58, CTL-64, CTL-66)

- [ ] GitHub Actions: `permissions` least privilege, actions pinned by SHA, OIDC to AWS (no long-lived keys).
- [ ] IAM roles per service with least privilege; no wildcard actions on KMS, S3 or Secrets Manager.
- [ ] Data stores, logs and backups in `ap-south-1` (DR in `ap-south-2` only if designed); S3 public
      access blocked; encryption on; versioning and Object Lock where the audit design needs them.
- [ ] Security groups: no 0.0.0.0/0 except the load balancer and the SIP/RTP ports LiveKit needs.
- [ ] WAF on public endpoints; rate rules for OTP and chat.
- [ ] CloudWatch and application logs kept 365 days in India (P5).
- [ ] NTP: the cloud's native time service (CERT-In FAQ Q42) or the NIC/NPL servers samay1.nic.in,
      samay2.nic.in, time.nplindia.org (FAQ Q43); timestamps in UTC with the zone recorded (FAQ Q40).

## Dependencies (CTL-61, CTL-62, CTL-63)

- [ ] New dependency approved by the user; maintained; no known advisories; licence compatible.
- [ ] `uv.lock` and `package-lock.json` updated; `pip_audit --skip-editable` and
      `npm audit --omit=dev --audit-level=high` clean.
