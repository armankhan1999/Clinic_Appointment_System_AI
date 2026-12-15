"""P3 Staff identity and access: stories S06-S09."""

from common import BE_AGENT, INT_AGENT, OPS_AGENT, UI, qa, story, t

story(
    "P3-S06",
    t("BE", "List and end your own sessions, and let admins see sessions within their scope",
      "`GET /api/v1/auth/sessions` and `DELETE /api/v1/auth/sessions/{session_id}` (backend LLD 7.3) plus admin "
      "`GET`/`DELETE /api/v1/staff/{staff_id}/sessions` (not yet in the LLD) returning device (parsed user agent), approximate city from "
      "IP (Proposed; needs an in-India IP-to-city source, a new dependency to approve, otherwise omit the city), sign-in time and last "
      "activity; a staff member outside the admin's scope returns 404. Done when: P3-S06-AC1 and AC4 pass.",
      6, acs=[1, 4], deps=["P3-S05-T02"]),
    t("BE", "Make revocation effective on every replica within 60 seconds",
      "Session lookup reads `platform.staff_sessions.revoked_at` on each request with no cache longer than 60 s across api replicas; "
      "revocation publishes `session.revoked` so open event streams close; audit `session.revoked` records who revoked whose sessions. "
      "Done when: the next request on any replica returns 401 within 60 s (P3-S06-AC2, NFR-SEC-2).",
      4, acs=[2], deps=["T01"]),
    t("BE", "Revoke a user's sessions automatically on a role change or MFA reset",
      "Hooks in the membership grant use case (P3-S05) and the MFA reset (P3-S02) call `revoke_all(user)` in the same unit of work. "
      "Done when: P3-S06-AC3 passes.",
      3, acs=[3], deps=["T02", "P3-S05-T03", "P3-S02-T04"]),
    t("FE", "Design 'My sessions' and the admin session view",
      "On `/account`: active sessions with device, approximate city, sign-in time and last activity, 'Sign out' per session and 'Sign out "
      "everywhere'; the same list on a staff member in `/settings/staff` for admins. Done when: axe passes and keyboard use works "
      "(P3-S06-AC1).",
      4, acs=[1], deps=["T01"], agent=UI),
    t("SEC", "Review session revocation timing and scope",
      "Verifies CTL-09 (server-side sessions) and NFR-SEC-2 (revocation within 60 s), including SSE stream closure. Done when: findings "
      "closed (P3-S06-AC2, AC4).",
      2, acs=[2, 4], deps=["T02"]),
    t("DOC", "Document the session list and revocation endpoints",
      "Add the own-session and admin-session endpoints and the 60-second revocation guarantee to `docs/api/staff-api.md`. Done when: "
      "matches the OpenAPI document (P3-S06-AC1, AC2).",
      1, acs=[1, 2], deps=["T02"], agent=BE_AGENT),
    qa("Automate the session management acceptance tests",
       "`apps/backend/tests/integration/test_staff_sessions.py` with two api app instances and `apps/web/tests/e2e/sessions.spec.ts`: a "
       "user with 2 sessions sees both with the fields and ends one (AC1); an admin's revocation makes the next request on the other "
       "instance return 401 within 60 s and is audited (AC2); a role change and an MFA reset each revoke sessions (AC3); a Whitefield admin "
       "viewing another branch's staff sessions gets 404 (AC4). Done when: all pass.",
       6, deps=["T03", "T04", "T05"]),
)

story(
    "P3-S07",
    t("BE", "Offboard a staff member in one step within 60 seconds",
      "`POST /api/v1/staff/{staff_id}/deactivate` (backend LLD 7.3, re-auth): deactivates the memberships, revokes every session, calls "
      "Cognito `AdminDisableUser` and `AdminUserGlobalSignOut`, and writes audit `staff.offboarded`. Done when: all four effects happen "
      "within 60 s of confirmation (P3-S07-AC1).",
      4, acs=[1], deps=["P3-S06-T02"]),
    t("INT", "Sync users disabled directly in Cognito every 5 minutes",
      "Job `identity.idp_sync` (backend LLD 8.5, every 5 minutes, Proposed): lists disabled users in the staff pool, revokes their "
      "sessions and marks memberships inactive with reason `idp_disabled`. Done when: P3-S07-AC2 passes.",
      6, acs=[2], deps=["T01"]),
    t("INT", "Deprovision SSO users through SCIM or a directory API where available, else at next sign-in",
      "A deprovisioning adapter interface in `apps/backend/src/clinic/identity/infra/deprovisioning.py`: provider-specific directory "
      "polling every 15 minutes where a chain offers SCIM or a directory API (inbound SCIM in Cognito is Not verified), otherwise a check "
      "at the user's next sign-in; removal deactivates the membership and revokes sessions within 15 minutes of SlotSense learning of "
      "it. `GET /api/v1/idp-connections/{idp_id}` reports `deprovisioning_mode` so the SSO page (P3-S04, R3) can state that removals "
      "take effect at next sign-in or at the session's absolute limit. The SSO path is exercised once P3-S04 ships. Done when: P3-S07-AC3 "
      "passes against a test provider.",
      8, acs=[3], deps=["T01"]),
    t("BE", "Suspend accounts with no sign-in for 90 days and list them for the access review",
      "Job `identity.dormant_accounts` (daily): accounts with no sign-in for 90 days (Proposed) are suspended, their branch admin is told "
      "through the staff notifier, and they are flagged for the DPO's access review (`access_review_items`, E02-S12). Done when: "
      "P3-S07-AC4 passes.",
      4, acs=[4], deps=["T01"]),
    t("SEC", "Review leaver handling and the deprovisioning gap",
      "Verifies CTL-11 (joiner, mover and leaver controls): offboarding completeness, sync interval, and the documented gap for providers "
      "without SCIM. Done when: findings closed (P3-S07-AC1, AC3).",
      2, acs=[1, 3], deps=["T03"]),
    t("DOC", "Document offboarding and the SSO removal behaviour for admins",
      "Add the deactivate endpoint to `docs/api/staff-api.md` and an admin guide section stating when removals in a chain's identity "
      "provider take effect and that 'Offboard' in SlotSense AI is immediate. Done when: reviewed (P3-S07-AC1, AC3).",
      1, acs=[1, 3], deps=["T03"], agent=BE_AGENT),
    qa("Automate the offboarding acceptance tests",
       "`apps/backend/tests/integration/test_offboarding.py` with a Cognito test double and a test SCIM or directory provider: Offboard "
       "deactivates, revokes, disables and audits within 60 s (AC1); a user disabled in Cognito is revoked with `idp_disabled` after the "
       "sync (AC2); a removed SSO user is deactivated within 15 minutes of the directory poll, and a provider without SCIM falls back to "
       "next-sign-in with the mode reported (AC3); an account idle 90 days is suspended, its admin told and it is listed for review (AC4). "
       "Done when: all pass.",
       8, deps=["T02", "T04", "T05"]),
)

story(
    "P3-S08",
    t("OPS", "Create the operator Cognito pool and serve `apps/ops` only to allow-listed addresses",
      "`infrastructure/terraform/modules/cognito-ops/`: separate operator user pool with MFA required (passkeys, email OTP fallback); an "
      "ECS service and CloudFront distribution for `apps/ops` on a registrable domain separate from the product domain, behind the WAF "
      "IP set from P1-S04 so other IPs are refused before the origin and logged. Done when: P3-S08-AC1 holds.",
      6, acs=[1], deps=["P1-S04-T02"]),
    t("FE", "Scaffold `apps/ops` on npm workspaces with the shared UI package",
      "Root npm workspaces (frontend decision FE-03) with `packages/ui` (tokens and primitives moved from `apps/web`), "
      "`packages/api-client` and `packages/config`; `apps/ops` on Next.js 16 with `output: 'standalone'`, same-origin `/api` (FE-01), "
      "nonce CSP, `__Host-ops_session` handling and the operator sign-in page; CI jobs updated to the root install. Done when: `npm run "
      "lint`, `npx tsc --noEmit`, `npm run test` and `npm run build` pass for `apps/web` and `apps/ops` (P3-S08-AC1).",
      12, acs=[1], deps=["T01"]),
    t("BE", "Sign operators in through their own pool with short server-side sessions",
      "`/api/ops/v1/auth/login`, `callback`, `reauth`, `logout`, `me` (backend LLD 7.5) reusing the staff OIDC code against the operator "
      "pool; sessions in `platform.operator_sessions` with 15-minute idle and 8-hour absolute limits (Proposed), cookie "
      "`__Host-ops_session` plus CSRF; MFA evidence required. Built now with a password plus email OTP on the local identity adapter (D-69). "
      "Sign-in uses its own database role and connection pool (D-71, for example `clinic_ops_signin` in `bootstrap_phase2.sql`): the only "
      "runtime role that reads `operators.password_hash`, inserts `operator_sessions` and updates an operator's sign-in fields; the ops role "
      "keeps none of these (platform revision `p002`). Changes to `operators` and new operator sessions are audited with `audit_row_change`, "
      "never with the hash, and the first operator is created by the owner, not through the API. Done when: operators sign in only through the "
      "operator pool (P3-S08-AC1), and a test proves that the ops role cannot open a session or approve its own request as a second operator.",
      6, acs=[1], deps=["P3-S01-T04"]),
    t("BE", "Request, approve and expire time-boxed read-only access grants",
      "`POST /api/ops/v1/access-grants` (tenant, reason, support ticket ID, scope read-only by default, at most 2 hours per the backlog; "
      "backend LLD 7.5 says up to 8 hours, flagged), `POST .../{grant_id}/approve` by a second operator (the requester gets 403 `SEGREGATION_OF_DUTIES`), "
      "`POST .../{grant_id}/revoke`; rows in `platform.operator_access_grants`; when the end time passes the next request returns 401 and "
      "the grant is closed, and extending needs a new request. Done when: P3-S08-AC2, AC3 and AC6 pass.",
      8, acs=[2, 3, 6], deps=["T03"]),
    t("BE", "Run operator actions in the tenant's context with tenant-visible audit and notices",
      "Under an active grant the ops backend calls tenant services with `Actor(kind='operator', grant_id=...)` and read-only enforcement "
      "unless write scope was approved; every action writes the tenant's `audit_log` with `actor_type = platform_operator`, grant ID and "
      "ticket ID, shown in the tenant's activity log and privacy centre; at grant start the tenant's DPO and chain admin get an email "
      "through the staff notifier (`shared.ports.Notifier`, an SES staff-email implementation; patient messaging stays with P4-S07). "
      "Done when: P3-S08-AC4 passes.",
      8, acs=[4], deps=["T04", "P2-S02-T01"]),
    t("BE", "Require the tenant's chain admin to approve operator write access",
      "Write-scope request on a grant creates a pending approval shown in the staff console; `POST /api/v1/operator-grants/{grant_id}/"
      "approve-write` (not yet in backend LLD 7.3; chain admin, re-auth) enables write; until then writes return 403. Done when: "
      "P3-S08-AC5 passes.",
      4, acs=[5], deps=["T05"]),
    t("FE", "Design the access-grant screens and the support-access banner",
      "`apps/ops` `/access-grants` (request with reason and ticket, approve, revoke, active and expired lists) and the clearly bannered "
      "'SlotSense support access' mode when an operator opens a tenant console; the staff-console approval card for write scope as a card on `/compliance/audit` (RENAMES.md). Done "
      "when: axe passes and the banner is visible on every page in support mode (P3-S08-AC2, AC5).",
      8, acs=[2, 5], deps=["T02", "T06"], agent=UI),
    t("SEC", "Review the break-glass model end to end",
      "ASVS Level 3 review. Verifies CTL-14 (platform operator access model) and CTL-67 (break-glass with tenant-visible audit): "
      "separation of duties, time limits, read-only default, audit completeness, IP restriction. Done when: findings closed "
      "(P3-S08-AC1, AC3, AC4, AC6).",
      4, acs=[1, 3, 4, 6], deps=["T05"]),
    t("DOC", "Write the operator break-glass procedure",
      "`docs/operations/runbooks/break-glass-access.md`: when access is justified, how to request and approve, write-scope approval by "
      "the tenant, what the tenant sees, and expiry. Done when: reviewed by the security lead (P3-S08-AC2, AC5).",
      2, acs=[2, 5], deps=["T06"], agent=OPS_AGENT),
    qa("Automate the break-glass acceptance tests",
       "`apps/backend/tests/integration/test_operator_access.py` and `apps/ops/tests/e2e/access-grants.spec.ts`: a non-allow-listed IP is "
       "refused by WAF in staging and logged (AC1); a request with reason and ticket approved by a second operator creates a read-only "
       "grant of at most 2 hours and the banner shows (AC2); self-approval gets 403 `SEGREGATION_OF_DUTIES` (AC3); actions under the grant appear in the tenant's "
       "audit log and privacy centre with grant and ticket IDs and the DPO and chain admin emails are sent (AC4); write needs the chain "
       "admin's approval (AC5); after the end time the next request gets 401 and the grant is closed (AC6). Done when: all pass.",
       12, deps=["T07", "T08", "T09"]),
)

story(
    "P3-S09",
    t("BE", "Require a second factor from the last 5 minutes for high-risk staff actions",
      "`apps/backend/src/clinic/identity/app/step_up.py` and an `@endpoint(risk='high')` marker: if the session's `mfa_at` is older than "
      "5 minutes the API returns 401 `STEP_UP_REQUIRED` and changes nothing; `GET /api/v1/auth/reauth` (Cognito `prompt=login`) refreshes "
      "`mfa_at`; within 5 minutes no new prompt appears. Applied to patient-data export, erasure approval, role or scope change, channel "
      "or connector binding change, refund, bulk send and operator-grant approval endpoints as they exist. Done when: P3-S09-AC1 and AC2 "
      "pass.",
      8, acs=[1, 2], deps=["P3-S02-T02"]),
    t("BE", "Audit every step-up attempt without codes, tokens or personal data",
      "Audit `auth.step_up` with actor, tenant, action type, result and request ID only; the audit writer's forbidden-keys guard "
      "(`services/audit.py:15`) extended for codes and tokens. Done when: P3-S09-AC3 passes.",
      2, acs=[3], deps=["T01"]),
    t("BE", "Fail CI when a role, export, money or delete endpoint lacks step-up protection",
      "Route-table test in `apps/backend/tests/unit/test_endpoint_metadata.py`: endpoints tagged as changing roles, exporting data, moving "
      "money or deleting data must carry `risk='high'` or a written `step_up_exempt` reason. Done when: a fixture endpoint without either "
      "fails the build (P3-S09-AC4).",
      4, acs=[4], deps=["T01"]),
    t("BE", "Send SSO users back through their provider with forced re-authentication",
      "For federated sessions, `/api/v1/auth/reauth` forwards `prompt=login` to the chain's provider and accepts the step-up only if that "
      "authentication completed within the last 5 minutes; if Cognito does not pass the federated authentication time (Not verified), "
      "fall back to a Cognito email one-time code. Tested against a test OIDC provider because chain SSO (P3-S04) ships in R3. Done when: "
      "P3-S09-AC5 passes against the test provider.",
      4, acs=[5], deps=["T01"]),
    t("FE", "Resume the high-risk action after step-up without re-entering the form",
      "In `packages/api-client`: on 401 `STEP_UP_REQUIRED` keep the pending request and form state in memory, navigate to "
      "`/api/v1/auth/reauth?next=<current path>`, and on return replay the request with the same `Idempotency-Key`. Done when: Vitest and "
      "Playwright tests show the action completing without retyping (P3-S09-AC1).",
      6, acs=[1], deps=["T01"]),
    t("FE", "Design the step-up prompt",
      "Interstitial explaining why confirmation is needed and what will happen next, with accessible focus handling, in English "
      "(staff screens add Hindi in R2). Done when: axe passes (P3-S09-AC1).",
      3, acs=[1], deps=["T05"], agent=UI),
    t("SEC", "Review step-up coverage and the federated path",
      "Verifies CTL-10 (step-up authentication for high-risk actions): coverage of the listed actions, the 5-minute window shared with "
      "E21-S02, and the SSO fallback. Done when: findings closed (P3-S09-AC1, AC4, AC5).",
      3, acs=[1, 4, 5], deps=["T03", "T04"]),
    t("DOC", "Document step-up protection, its problem code and the exemption rule",
      "Add `STEP_UP_REQUIRED`, the list of protected action types, the client replay rule and how to record an exemption to "
      "`docs/api/staff-api.md` and the backend standards. Done when: reviewed (P3-S09-AC1, AC4).",
      1, acs=[1, 4], deps=["T03"], agent=BE_AGENT),
    qa("Automate the step-up acceptance tests",
       "`apps/backend/tests/integration/test_step_up.py` with a fixed clock and `apps/web/tests/e2e/step-up.spec.ts`: an export with MFA "
       "older than 5 minutes gets 401 `STEP_UP_REQUIRED` and no change, then completes after re-authentication without re-entering the "
       "form (AC1); a second high-risk action within 5 minutes is not prompted and one after 5 minutes is (AC2); audit rows hold no code, "
       "token or personal data (AC3); the CI rule fails on an unmarked endpoint (AC4); a federated user is sent through the test provider "
       "with forced re-authentication and an older authentication is refused (AC5). Done when: all pass.",
       8, deps=["T02", "T06", "T07"]),
)
