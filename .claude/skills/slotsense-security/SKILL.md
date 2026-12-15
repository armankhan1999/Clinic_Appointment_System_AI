---
name: slotsense-security
description: SlotSense AI application and platform security rules - OWASP Top 10:2025, OWASP API Security Top 10 2023, OWASP LLM 2025 and Agentic 2026, ASVS 5.0.0 (Level 2 product-wide, Level 3 for identity, payments and compliance modules), authentication and sessions, tenant-aware authorisation, input validation, secrets and per-tenant encryption, files, webhooks, SSRF egress, logging and audit, error handling, supply chain, threat-model upkeep and security review reports. Use for any change that touches identity, money, personal data, files, webhooks, AI, infrastructure or dependencies, and for every security review.
when_to_use: '"security review", "threat model", "OWASP", "ASVS", "authentication", "authorization", "session", "CSRF", "secrets", "KMS", "encryption", "webhook signature", "SSRF", "file upload", "audit log", "VAPT", "WASA", "vulnerability", "pen test", "CERT-In incident"'
---

# SlotSense AI security

SlotSense holds Indian patients' identities, appointments, payments references and health documents for
many hospitals in one platform. The two failures that end the business are a cross-tenant leak and a
breach the hospital learns about from someone else. Every control below exists to prevent one of them or
to prove, afterwards, what happened.

## Baselines (exact lists in [references/baseline-lists.md](references/baseline-lists.md))

| Baseline | Use |
|---|---|
| OWASP Top 10:2025 | Web and API review headings; replaces the 2021 mapping in `docs/security/security-review.md` |
| OWASP API Security Top 10 2023 | Every endpoint, BFF route and webhook |
| OWASP LLM Top 10 2025 and Agentic Top 10 2026 | Every AI change (checklist in `slotsense-ai-engineering`) |
| OWASP ASVS 5.0.0 | **Level 2** for the product; **Level 3** for identity (P3, E07, E08), payments (E19, E05 billing) and the compliance centre (E02) |
| India: DPDP Rules 2025, CERT-In Directions 2022 | Breach, logging and retention duties (`slotsense-india-healthcare-compliance`) |

## Phase 2 documents (in `phase 2/`)

| Document | Read |
|---|---|
| `SlotSense-AI-Phase-2-Security-Architecture.html` | Threat catalogue `TH-nn` (section 4) and control catalogue CTL-01..CTL-75 (section 5); link as `#CTL-28` |
| `SlotSense-AI-Phase-2-Product-Backlog.html` | P3 (staff identity), P7 (security assurance), NFR-SEC-1..6, NFR-PRIV-1..8, NFR-OBS-4..5; link as `#P3-S02` or `#NFR-SEC-4` |
| `SlotSense-AI-Phase-2-HLD.html` | Section 6 (tenancy), 7 (identity), 9 (external exchanges), 11 (security layers); ADR-204, ADR-206, ADR-209, ADR-211, ADR-212, ADR-225, ADR-228 |
| `SlotSense-AI-Phase-2-LLD.html` | Section 2 (roles, grants, RLS templates), 5 (data protection), 7 (API rules), 12 (BFF and session flow) |
| `SlotSense-AI-Phase-2-Task-Tracker.html`, `index.html` | `[SEC]` review tasks; the document map |

The backlog's acceptance criteria win on behaviour. Where the Security Architecture differs from a
criterion, build to the criterion and tell the user.

## What Phase 1 already does (keep it; extend it to tenants)

Evidence: `docs/security/security-review.md` (2026-11-04) and `docs/security/threat-model.md` (T-01..T-23).
- Staff sessions: server-side, token stored as SHA-256 hash, cookie `HttpOnly`, `SameSite=Lax`, `Secure` in
  production (`apps/backend/src/clinic/api/routes_auth.py:60-62`); CSRF header `X-CSRF-Token` on writes
  (`api/deps.py:18`, `:60`); argon2id passwords; lockout after 5 failures in 15 minutes; 12 h absolute and
  60 min idle timeouts.
- Authorisation at the API (`api/deps.py` `current_staff`, `require_admin`); patient identity from the
  chat session, never from the model (`agent/tools.py:43`).
- Parameterised SQL only, `hide_parameters=True`; append-only `audit_log` (trigger plus revoked
  UPDATE/DELETE); log redaction of chat text, names, phones and secrets (`observability.py:23`).
- Security headers on the API and dashboard; OpenAPI only in development; dependencies and CI actions pinned.

Known gaps (from the threat model): RLS policies are `USING (true)` for the app role
(`apps/backend/migrations/versions/0001_baseline.py:373`), so isolation is in application code only; no
secret scanning in CI; no privacy impact assessment; keyword-only emergency matching.

## Non-negotiables

1. **Tenant first.** Tenant comes from the authenticated session, the receiving channel number or the
   signed webhook account, never from a path, body, header or model output the caller controls. Every
   query runs in a transaction with the tenant set, under FORCE RLS, with an app role that owns no tables
   (ADR-204). Another tenant's object ID always returns 404, never 200 or 403, so existence never leaks
   (P2-S10-AC2). Isolation rules: `slotsense-multitenancy`.
2. **Authorise every object.** Each endpoint checks role, branch or department scope, plan entitlement
   (ADR-227) and object ownership in the service layer (API1 BOLA, API3, API5 BFLA). No authorisation in
   the frontend only. A role without the permission gets 403 `forbidden` (P3-S05-AC3); a plan without the
   feature gets 403 `feature_not_in_plan` (E01-S02-AC5). An object in a branch or department outside the
   caller's scope returns 404, like another tenant's (P2-S06-AC4, P3-S05-AC2, P3-S06-AC4, E01-S04-AC7,
   E13-S02-AC6, E19-S05-AC5).
3. **Validate at every trust boundary.** Pydantic models with `extra="forbid"`, length and range limits,
   enums, E.164 phones, UUIDs; reject, never coerce silently. Output is encoded by the renderer, never
   built as HTML strings.
4. **Secrets never in code, logs, URLs or tickets.** AWS Secrets Manager or SSM in `ap-south-1`; per-tenant
   credentials (WhatsApp tokens, Razorpay OAuth tokens, HIS keys, ABDM client secrets) envelope-encrypted
   with a per-tenant data key under KMS keys held in India. Rotate on staff exit and on suspicion.
5. **Sign and dedupe every webhook.** HMAC over the raw body with a constant-time compare, reject before
   parsing, dedupe on the provider event ID in an inbox table, acknowledge in under 2 s, process from the
   queue (P4). Details in [references/secure-coding-checklist.md](references/secure-coding-checklist.md).
6. **No server-side fetch of user-supplied URLs.** Outbound calls go only to an allowlist of provider
   hosts per environment (API7 SSRF, CTL-05); HIS connectors use per-tenant configured endpoints
   validated at setup.
7. **Never log** secrets, tokens, OTPs, passwords, full phone numbers, Aadhaar or ABHA numbers, chat or
   call text, or clinical text. Log IDs and masked values: phones to the last 4 digits, other values as
   `[REDACTED:<type>]`, proven by a 200+ case corpus in CI (P5-S02-AC2, NFR-PRIV-8). Every create, update, delete and security event
   writes an audit row: actor, tenant, action, entity, before/after hash, request ID, IP, user agent
   (hash-chained, ADR-225).
8. **Errors:** RFC 9457 problem details (ADR-222); stable error codes; no stack traces, SQL, provider
   messages or internal IDs of other tenants in responses.
9. **Supply chain:** exact pins (`uv.lock`, `package-lock.json`), actions pinned by SHA, `pip_audit` and
   `npm audit --omit=dev --audit-level=high` in CI (`.github/workflows/ci.yml`), plus secret scanning,
   SAST, container scanning and SBOM added by P7. Ask before adding any dependency; check maintenance and
   advisories first.
10. **Time and logs:** clocks synced to NIC/NPL NTP (or the cloud time service, CERT-In FAQ Q42), UTC
    with zone recorded; security logs kept 365 days in India (P5) to cover CERT-In's 180 days and DPDP's
    one year.

## Authentication and sessions (P3, P8; controls CTL-07..CTL-14)

| Rule | Source |
|---|---|
| Staff sign in through Cognito (`ap-south-1`); the backend is a confidential OIDC client (code flow with PKCE), exchanges the code server-side, stores only a token hash in `staff_sessions` and sets `clinic_session` (HttpOnly, Secure, SameSite=Lax). No Cognito token reaches the browser; the API never accepts a bare JWT for staff (revoked JWTs still verify offline) | P3-S01-AC1, FE-04, CTL-09 |
| `X-CSRF-Token` on every write; missing or wrong gives 403 reason `csrf` | P3-S01-AC2 |
| 60 min idle, 12 h absolute; revocation effective within 60 s on any replica; role change, MFA reset and offboarding revoke sessions | NFR-SEC-2, P3-S06, P3-S07 |
| Callback with mismatched `state` or `nonce`, or a reused code: 400, no session, `login.callback_rejected` logged | P3-S01-AC4 |
| No app client may write any custom attribute; tenant, role and scope come only from our database | P3-S01-AC7, CTL-08 |
| MFA for 100% of staff and operators; 5 wrong codes block sign-in for 15 minutes | NFR-SEC-2, P3-S02 |
| MFA factor: a passkey, or password plus email OTP on a device that cannot hold a passkey. No TOTP authenticator app and no SMS, because the Cognito disaster-recovery replica cannot verify TOTP. Not verified: whether a pool with MFA required accepts passkey sign-in as meeting the MFA rule (P3-S02 notes) | P3-S02-AC1, FE-04a, CTL-07 |
| Step-up: fresh MFA within 5 minutes before signing a prescription or approving a controlled document | E15-S02-AC2, E21-S02-AC1 |
| Chain SSO: one app client per chain IdP; users matched by provider and subject; a user of tenant B's domain refused on tenant A's IdP; break-glass local admin with MFA | P3-S04, FE-04a |
| Platform operators: separate pool, IP allowlist, second-operator approval, no self-approval, grant of at most 2 hours (Proposed), read-only by default, write needs the tenant's chain admin, every action visible to the tenant | P3-S08, CTL-14, CTL-67 |
| Patient OTP, one policy for every patient OTP (web, voice, documents): 6 digits, 5 minutes, single use, WhatsApp authentication template then SMS; 3 wrong attempts invalidate the code and block new codes for 15 minutes; at most 5 codes per number per hour; codes never logged, phones logged to the last 4 digits | P8-S03-AC1..AC4, E11-S03-AC3, E15-S04-AC2 |
| Patient session cookie host-only, HttpOnly, Secure, SameSite=Lax, bound to tenant and account holder; 30 min idle (P8-S03-AC3, Proposed) and 2 h absolute (LLD-frontend proposed decision; no backlog criterion states it). Document links are presigned URLs valid 5 minutes, issued only after the authorisation check | P8-S03-AC3, P8-S05-AC1, E08-S05-AC4, E11-S08-AC4 |
| Dormant staff accounts suspended after 90 days without sign-in (Proposed) | P3-S07-AC4 |

## Vulnerability SLA (P7-S08, NFR-SEC-4; values Proposed)

- 0 unresolved critical or high findings at merge (SAST, dependency, secret, container and IaC scans).
- Fix by: critical 7 days, high 30, medium 90, low 180. Past due: owner and engineering lead notified daily.
- Risk acceptance: reason, approver and expiry of at most 90 days. Scanner suppression: reason, expiry of
  at most 90 days and a security reviewer's approval (P7-S01-AC4).
- A committed secret fails the build and is rotated even after the commit is removed (P7-S01-AC3).

## How to work

### When building (security engineer fixing, or any agent touching a sensitive area)
1. Read the story, the Security Architecture threats `TH-nn` and controls `CTL-nn` it maps to, and the
   code with its tests.
2. Write the abuse cases as failing tests first: cross-tenant read and write, wrong role, wrong branch,
   missing CSRF, replayed webhook, oversized input, injection strings, expired token.
3. Fix the root cause in the service or data layer, not by hiding a button.
4. Run the full checks (`slotsense-delivery`); quote the security test names and output.

### When reviewing
Follow [references/review-and-threat-model.md](references/review-and-threat-model.md): scope, the
per-layer checklist in [references/secure-coding-checklist.md](references/secure-coding-checklist.md),
OWASP and ASVS mapping, findings with severity and evidence, threat-model update, report.

## Escalate immediately

A suspected real incident (data seen by the wrong tenant, leaked credential, unknown access in logs):
stop, tell the user with the evidence, do not delete anything. CERT-In expects a report within 6 hours of
noticing (Directions of 28 Apr 2022), and the hospital, as data fiduciary, must notify the Data Protection
Board without delay and in detail within 72 hours (DPDP Rule 7, from 13 May 2027). The hospital depends on
our notice to meet that clock.
