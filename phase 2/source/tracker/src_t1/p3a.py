"""P3 Staff identity and access: stories S01-S05."""

from common import BE_AGENT, DB_AGENT, INT_AGENT, OPS_AGENT, UI, qa, story, t

story(
    "P3-S01",
    t("OPS", "Create the staff Cognito user pool and a confidential app client with no attribute writes",
      "`infrastructure/terraform/modules/cognito-staff/`: user pool in `ap-south-1` with managed login, a confidential app client "
      "(secret in Secrets Manager) allowing only the authorization-code grant with PKCE and the callback "
      "`https://app.<product-domain>/api/v1/auth/callback`, and an explicit minimal `write_attributes` list with no custom attribute "
      "(frontend decision FE-04a). A CI policy check on the Terraform plan JSON fails if any app client can write a custom attribute. "
      "Done when: P3-S01-AC1 (pool and client) and AC7 hold.",
      6, acs=[1, 7], deps=["P1-S05-T01"]),
    t("DB", "Write platform revision p002 for staff sessions, sign-in state and operator identity",
      "`p002` (data LLD 4.9): `platform.staff_sessions` (token hash only, tenant, membership, `auth_time`, `mfa_at`, idle and absolute "
      "expiry), `platform.oidc_login_states` (hashed state and nonce, encrypted PKCE verifier, 10-minute expiry, `consumed_at`), "
      "`platform.staff_identity_index`, `platform.idp_connections`, `platform.operators`, `platform.operator_sessions`, "
      "`platform.operator_access_grants`, `platform.role_templates`, and the definer functions `resolve_staff_session`, "
      "`create_staff_session`, `revoke_staff_session`, `staff_tenants_for_sub` (template T6). Done when: the revision round-trips and "
      "the platform schema lint passes (P3-S01-AC1, AC4).",
      8, acs=[1, 4], deps=["P2-S01-T01"]),
    t("DB", "Write tenant revision 0010 for identity tables and Cognito columns on `staff_users`",
      "`0010_identity.py` (data LLD 4.6): `roles`, `role_permissions`, `memberships`, `patient_sessions`, `otp_challenges`, "
      "`access_reviews`, `access_review_items`, `staff_invitations` born final with RLS template T1; new `staff_users` columns "
      "(`cognito_sub`, `email`, doctor link) with unique keys built concurrently; `username`, `password_hash` and `role` lose NOT NULL "
      "(metadata-only). Downgrade restores NOT NULL by the CHECK route and stops if a Cognito-only user exists. Done when: the revision "
      "round-trips and the tenancy lint passes (P3-S01-AC1).",
      8, acs=[1], deps=["P2-S04-T05"]),
    t("BE", "Implement Cognito sign-in with the backend as OIDC client and server-side sessions",
      "`apps/backend/src/clinic/identity/` (`api/staff.py`, `app/staff_auth.py`, `infra/cognito.py`), replacing "
      "`api/routes_auth.py` (backend LLD 6.10): `GET /api/v1/auth/login` (state, nonce, PKCE S256 stored in `oidc_login_states`, "
      "same-origin `next` only) and `GET /api/v1/auth/callback` (single-use state, server-side code exchange, ID token validation of "
      "issuer, audience, nonce and expiry, Cognito tokens discarded). Creates a `platform.staff_sessions` row with the token hash and "
      "sets `clinic_session` (httpOnly, Secure, SameSite=Lax); no Cognito token reaches the browser. A wrong or reused state, nonce or "
      "code returns 400 `LOGIN_STATE_INVALID`, creates no session and logs `login.callback_rejected` with IP and user agent. Audit "
      "`auth.signed_in` and `auth.signed_out`. Done when: P3-S01-AC1 and AC4 pass.",
      12, acs=[1, 4], deps=["T01", "T02", "T03"]),
    t("BE", "Keep Phase 1 session limits and CSRF, and degrade gracefully when Cognito is slow",
      "Port the session and CSRF mechanics from `services/staff_auth.py` (60-minute idle and 12-hour absolute, `:42-43`; HMAC-derived "
      "CSRF, `:103-108`) to the new session table; a state-changing request without a matching `X-CSRF-Token` returns 403 `FORBIDDEN` "
      "with reason `csrf` and changes nothing (as `api/deps.py:60-65`); an expired session returns 401 and clears the cookie with a "
      "reason the login page can show. Cognito calls time out at 5 s: sign-in returns 503 with the 'Sign-in is unavailable right now' "
      "message and support link, an alert fires, and existing sessions keep working because they never call Cognito. Done when: "
      "P3-S01-AC2, AC3 and AC5 pass.",
      6, acs=[2, 3, 5], deps=["T04"]),
    t("FE", "Wire the console sign-in flow, session-ended reasons and the unavailable state",
      "`apps/web/app/login/` and `apps/web/lib/api/client.ts`: work email then a top-level navigation to `/api/v1/auth/login?login_hint="
      "&next=`; a 401 clears the query cache and returns to `/login?next=` with the session-ended reason; the Cognito-unavailable answer "
      "renders the support message; a sign-in after idle expiry adds `prompt=login` (frontend LLD 12.8). Done when: Vitest and "
      "Playwright tests cover the flows (P3-S01-AC3, AC5).",
      4, acs=[3, 5], deps=["T05"]),
    t("FE", "Design accessible sign-in, callback-error and session-ended pages in English",
      "Screens for `/login`, the callback error and `/signed-out` with `packages/ui` tokens: every field and error labelled and "
      "announced, visible focus, contrast at least 4.5:1, English strings from `packages/i18n` (staff screens add Hindi in R2, frontend "
      "LLD 12.14); product name 'SlotSense AI' only. Done when: the automated part of P3-S01-AC6 (labels, keyboard, contrast, axe) "
      "passes in CI.",
      6, acs=[6], deps=["T06"], agent=UI),
    t("SEC", "Review staff sign-in, sessions and Cognito hardening",
      "ASVS 5.0 Level 3 review of authentication and session handling. Verifies CTL-07 (Cognito sign-in), CTL-08 (Cognito hardening, "
      "including no attribute writes) and CTL-09 (server-side sessions with cookie and CSRF). Done when: findings closed (P3-S01-AC1, "
      "AC2, AC4, AC7).",
      4, acs=[1, 2, 4, 7], deps=["T05"]),
    t("DOC", "Document the auth endpoints and the new Cognito variables",
      "Update `docs/api/staff-api.md` (login, callback, logout, me; problem codes) and add `COGNITO_STAFF_USER_POOL_ID`, "
      "`COGNITO_STAFF_CLIENT_SECRET`, `STAFF_APP_ORIGIN` and related variables from backend LLD 11.2 to `.env.example`. Done when: the "
      "CI `.env.example` check passes (P3-S01-AC1).",
      2, acs=[1], deps=["T04"], agent=BE_AGENT),
    qa("Automate the staff sign-in acceptance tests",
       "`apps/backend/tests/integration/test_cognito_login.py` against a local OIDC test provider (no real Cognito in CI) and "
       "`apps/web/tests/e2e/login.spec.ts`: callback creates a session row with a hash only and the cookie attributes, and no Cognito token "
       "appears in any response or browser storage (AC1); write without CSRF gives 403 `csrf` and no change (AC2); idle and absolute "
       "expiry with a fixed clock give 401, a cleared cookie and the message (AC3); wrong state, wrong nonce and a reused code each give "
       "400 with no session and a `login.callback_rejected` event (AC4); a provider delay over 5 s shows the message, fires the alert and "
       "leaves existing sessions working (AC5); labels, keyboard, contrast and axe on the English pages in CI, plus the manual NVDA and TalkBack pass recorded for each release (AC6); the plan-JSON policy check fails on a "
       "client with custom-attribute writes (AC7). Done when: all pass.",
       12, deps=["T07", "T08", "T09"]),
)

story(
    "P3-S02",
    t("OPS", "Require MFA in the staff pool with passkeys and email OTP, and no TOTP or SMS",
      "In `modules/cognito-staff/`: MFA required, passkey (WebAuthn) sign-in and email OTP as the factors, TOTP and SMS disabled "
      "(the Cognito DR replica cannot verify TOTP; KNOWN-CONFLICTS item 6). Not verified: whether a pool with MFA required accepts "
      "passkey sign-in as meeting the MFA rule; prove it in a sandbox pool first and record the result. Done when: a new user must enrol "
      "before reaching any page and only those factors are offered (P3-S02-AC1).",
      4, acs=[1], deps=["P3-S01-T01"]),
    t("BE", "Block console access until MFA is enrolled and audit enrolment",
      "In the callback: accept a session only when the ID token shows a completed second factor (claim to confirm in the sandbox; Not "
      "verified) or a passkey sign-in; otherwise redirect to enrolment in managed login. Record `mfa_at` on the session and audit "
      "`auth.mfa_enrolled` on first enrolment. Done when: P3-S02-AC1 passes.",
      4, acs=[1], deps=["T01", "P3-S01-T04"]),
    t("BE", "Lock sign-in for 15 minutes after 5 wrong one-time codes",
      "Use Cognito's lockout if it matches 5 failures in 15 minutes; otherwise count failures from Cognito authentication events (Lambda "
      "trigger) and refuse sign-in for 15 minutes, matching Phase 1 (`services/staff_auth.py:45-47`). Log a security event on lockout; "
      "record any difference from Cognito's own behaviour in `docs/tracking/decision-log.md`. Done when: the 6th attempt after 5 wrong "
      "codes is blocked (P3-S02-AC2).",
      4, acs=[2], deps=["T01"]),
    t("BE", "Let an admin reset a staff member's MFA, revoking every session",
      "`POST /api/v1/staff/{staff_id}/mfa-reset` (not yet in backend LLD 7.3; re-auth): removes the user's registered factors in Cognito, "
      "revokes all of the user's sessions, forces enrolment at next sign-in and writes audit `auth.mfa_reset`, which the DPO's privacy "
      "centre lists through the compliance audit view. Done when: P3-S02-AC3 passes.",
      4, acs=[3], deps=["T02", "P3-S05-T02"]),
    t("BE", "Report active staff without MFA per branch for the DPO",
      "`GET /api/v1/compliance/mfa-coverage` (backend LLD, RENAMES.md): count of active staff without an enrolled factor per branch from "
      "`staff_users` and Cognito, with names visible only to admins of that scope (scope check through `Access.authorize`). Done when: "
      "P3-S02-AC4 passes.",
      4, acs=[4], deps=["T02", "P3-S05-T02"]),
    t("FE", "Design the MFA status, reset action and DPO MFA report screens",
      "MFA status on `/account`, the reset action with confirmation in `/settings/staff`, and the DPO report at `/compliance/mfa` (new "
      "route, not in frontend LLD 12.5) showing counts per branch and names only for permitted scopes. Done when: axe passes and the "
      "screens are reviewed against the design skill (P3-S02-AC3, AC4).",
      6, acs=[3, 4], deps=["T04", "T05"], agent=UI),
    t("SEC", "Review the MFA policy, lockout and reset flow",
      "Verifies CTL-07 (enforced MFA) and CTL-08 (Cognito hardening): no TOTP or SMS factor reachable, lockout effective, reset revokes "
      "sessions. Done when: findings closed (P3-S02-AC1, AC2, AC3).",
      3, acs=[1, 2, 3], deps=["T03", "T04"]),
    t("DOC", "Document the MFA endpoints and the staff enrolment guide",
      "Add the MFA reset and MFA coverage report endpoints to `docs/api/staff-api.md` and a staff guide for passkey and email-code "
      "enrolment, including why authenticator apps and SMS are not offered. Done when: reviewed (P3-S02-AC1, AC3, AC4).",
      2, acs=[1, 3, 4], deps=["T05"], agent=BE_AGENT),
    qa("Automate the MFA acceptance tests",
       "`apps/backend/tests/integration/test_staff_mfa.py` with the OIDC test provider and a sandbox-pool check script: first sign-in "
       "without a factor cannot reach any page, enrolment is audited and TOTP and SMS are not offered (AC1); 5 wrong codes then a 6th "
       "attempt is blocked for 15 minutes with a security event (AC2); MFA reset revokes all sessions, forces re-enrolment and appears in "
       "the privacy centre audit view (AC3); the report shows 0 unenrolled active staff per branch and hides names outside the viewer's "
       "scope (AC4). Done when: all pass.",
       8, deps=["T06", "T07"]),
)

story(
    "P3-S03",
    t("BE", "Migrate active Phase 1 staff to Cognito invitations with mapped tenant-1 memberships",
      "Job `identity.migrate_phase1_staff` in `apps/backend/src/clinic/identity/jobs.py`: for each active `staff_users` row of tenant 1, "
      "create a Cognito user by invitation (no password hash exported), set `cognito_sub`, link `staff_identity_index`, and create a "
      "membership with the role mapped (receptionist -> Front-desk executive, admin -> Branch admin); inactive accounts are skipped and "
      "listed; one audit row `staff.migrated` per user; the run report shows counts migrated, skipped and failed. Done when: P3-S03-AC1, "
      "AC4 and AC5 pass.",
      8, acs=[1, 4, 5], deps=["P3-S01-T04", "P3-S05-T01", "P2-S05-T01"]),
    t("BE", "Expire invitations after 7 days and let an admin resend them",
      "Invitation validity of 7 days (Proposed in the backlog; the data LLD's `staff_invitations` note says 72 hours, flagged) through "
      "Cognito's temporary-password validity and our `staff_invitations` row; `POST /api/v1/staff/{staff_id}/invitations/resend` for "
      "admins. The invited user sets a password and enrols MFA (P3-S02). Done when: P3-S03-AC2 passes.",
      4, acs=[2], deps=["T01", "P3-S02-T02"]),
    t("BE", "Switch Phase 1 password sign-in off with a flag that can be reversed for 30 days",
      "Flag `LEGACY_PASSWORD_LOGIN` (backend LLD 11.2) read from SSM with a cache of at most 5 minutes: when `false`, "
      "`POST /api/v1/auth/login` returns 410 `LEGACY_LOGIN_DISABLED` (backend LLD 7.3, 11.1); setting it back to `true` restores "
      "local sign-in within 5 minutes during the first 30 days. "
      "Done when: P3-S03-AC3 passes.",
      3, acs=[3], deps=["T01"]),
    t("OPS", "Hold the cut-over flag in SSM per environment with a dated rollback window",
      "SSM parameter `LEGACY_PASSWORD_LOGIN` per environment, change permission limited to the release approvers, and a reminder at day 30 to "
      "schedule contract revision 0028 (drops password columns). Done when: the flag can be flipped by the runbook in each environment "
      "(P3-S03-AC3).",
      2, acs=[3], deps=["T03"]),
    t("SEC", "Review the staff account migration",
      "Verifies CTL-11 (joiner, mover and leaver controls) and CTL-07: no password hash leaves the database, role mapping grants no "
      "extra access, and rollback does not re-enable disabled accounts. Done when: findings closed (P3-S03-AC1, AC3).",
      2, acs=[1, 3], deps=["T03"]),
    t("DOC", "Write the Cognito cut-over runbook and staff notice",
      "`docs/operations/runbooks/staff-cognito-cutover.md`: run order, invitation resend, flag flip and rollback within 30 days, run "
      "report review; decision-log entry. Done when: used in the staging rehearsal (P3-S03-AC2, AC3, AC5).",
      2, acs=[2, 3, 5], deps=["T04"], agent=BE_AGENT),
    qa("Automate the staff migration acceptance tests",
       "`apps/backend/tests/integration/test_staff_migration.py` with a Cognito test double at the adapter boundary: each active user "
       "gets a Cognito user and a mapped membership and no hash is sent (AC1); invitation expires after 7 days with a fixed clock and "
       "resend works (AC2); `LEGACY_PASSWORD_LOGIN=false` gives 410 `LEGACY_LOGIN_DISABLED` and `true` restores sign-in within 5 minutes (AC3); inactive accounts are skipped and "
       "listed (AC4); one audit row per user and correct counts in the report (AC5). Done when: all pass.",
       8, deps=["T05", "T06"]),
    t("BE", "Remove the Phase 1 password sign-in path after the 30-day rollback window, before contract 0028",
      "The release that precedes contract 0028 (data LLD 4.6 row 0028: 30 days after local login is switched off, P3-S03-AC3; rule "
      "M-1). Once the 30-day rollback window has closed, `POST /api/v1/auth/login` returns 410 `LEGACY_LOGIN_DISABLED` whatever the "
      "flag says, and the Phase 1 staff-user writes end as backend LLD 7.8 states (`POST /api/v1/staff-users` and "
      "`POST /api/v1/staff-users/{id}/unlock` return 410 after cut-over; the Phase 1 staff-user aliases read roles from role "
      "assignments). Remove every read and write of `staff_users.password_hash`, `role`, `failed_attempts`, `first_failed_at` and "
      "`locked_until`, of `login_failures` and of `clinic.staff_sessions` (Phase 1 users: `services/staff_auth.py`, "
      "`services/admin.py`, `api/routes_auth.py`) and their mappings in `db/models.py` (`StaffUser` columns, `LoginFailure`, "
      "`StaffSession`). The AC3 rollback case of T07 applies to the first 30 days; from this release it asserts 410 with the flag in "
      "either state. Done when: P3-S03-AC3's rollback window is closed in code and the backend suite passes against a test schema "
      "without those columns and tables.",
      6, acs=[3], deps=["T03", "T04", "P3-S01-T04", "P3-S05-T02"]),
    t("DB", "Write contract revision 0028: drop Phase 1 password columns, `login_failures` and `clinic.staff_sessions`",
      "Tenant revision `0028` with `PHASE = \"contract\"` (data LLD 4.6 row 0028): after the pre-contract logical dump of the affected "
      "tables to S3 (rule M-12), drop `staff_users.password_hash`, `role`, `failed_attempts`, `first_failed_at` and `locked_until`, and "
      "the tables `login_failures` and `clinic.staff_sessions` (staff sessions live in `platform.staff_sessions`, revision p002, "
      "data LLD 3.3). The migration gate (P1-S06-T03) holds it until `LEGACY_PASSWORD_LOGIN=false` has been in force for 30 days and "
      "the release of T08 has run for 7 days. Downgrade restores structure only, nullable as revision 0010 left them; password hashes "
      "are not restored (staff sign in through Cognito). Done when: the revision round-trips in "
      "`apps/backend/tests/integration/test_migrations.py`, the tenancy lint passes, and P3-S03-AC3's 30-day window has closed before "
      "it can run.",
      4, acs=[3], deps=["T08", "P3-S01-T02", "P3-S01-T03"]),
)

story(
    "P3-S04",
    t("INT", "Build the Cognito identity-provider adapter for chain SAML and OIDC connections",
      "`apps/backend/src/clinic/identity/infra/cognito_idp.py`: create, update and disable a SAML or OIDC identity provider in the staff "
      "pool with one app client per provider (1:1, frontend FE-04a), attribute mapping for email, name and groups, and a test sign-in "
      "URL that creates no session. Done when: a sandbox provider can be created and tested (P3-S04-AC1).",
      8, acs=[1], deps=["P3-S01-T01"]),
    t("DB", "Store group-to-role mappings for each identity provider",
      "Tenant table `idp_group_mappings` (now defined in the data LLD, RENAMES.md): `tenant_id`, idp connection "
      "id, group name, role id, branch or department scope; RLS template T1; unique per (tenant, connection, group, scope). Done when: "
      "the tenancy lint passes and mappings drive P3-S04-AC3.",
      3, acs=[3], deps=["P3-S01-T03"]),
    t("BE", "Expose idp-connection endpoints that save a provider only after a passing test",
      "`GET`/`POST /api/v1/idp-connections`, `PATCH /api/v1/idp-connections/{idp_id}` and `POST /api/v1/idp-connections/{idp_id}/test` (backend LLD 7.3, entitlement "
      "`F1.chain`, re-auth): the provider is saved as `active` only after a test sign-in returned email, name and groups; every change is "
      "audited `idp_connection.changed` with before and after values and certificates shown by fingerprint only. Done when: P3-S04-AC1 "
      "and AC6 pass.",
      8, acs=[1, 6], deps=["T01"]),
    t("BE", "Send users to their chain's provider by email domain and refuse cross-tenant sign-in",
      "In `/api/v1/auth/login`: look up the email domain in `idp_connections.email_domains` and redirect with the provider name; password "
      "sign-in for a domain with an enforced provider is refused. A callback whose federated user's domain belongs to another tenant than "
      "the provider's tenant is refused and logs a security event. Done when: P3-S04-AC2 and AC4 pass.",
      6, acs=[2, 4], deps=["T03"]),
    t("BE", "Create or update memberships from mapped groups at sign-in",
      "On each federated sign-in, map the received groups through `idp_group_mappings` to roles and scopes and create or update the "
      "user's memberships (audit `membership.synced`); a user with no mapped group gets no membership and sees 'Ask your administrator "
      "for access'. Federated users are matched by provider and subject, never by email (FE-04a). Done when: P3-S04-AC3 passes.",
      6, acs=[3], deps=["T02", "T04"]),
    t("BE", "Handle a chain provider outage and keep a break-glass local admin",
      "When the chain's provider fails, the sign-in page says the hospital's sign-in service is unavailable; existing sessions continue to "
      "their limits; one Cognito-local chain admin account with MFA per SSO tenant is exempt from domain enforcement. Done when: "
      "P3-S04-AC5 passes.",
      4, acs=[5], deps=["T04"]),
    t("FE", "Design the SSO settings screens with test sign-in and group mapping",
      "`/settings/sso` (frontend LLD 12.5): upload SAML metadata or enter an OIDC issuer and client, 'Test connection' opening a new window "
      "and showing the attributes received, email domains, group-to-role mappings, and 'Enforce SSO' enabled only after a passing test; "
      "states the deprovisioning mode reported by P3-S07. Done when: axe passes and the flow is reviewed (P3-S04-AC1, AC3).",
      8, acs=[1, 3], deps=["T03", "T05"], agent=UI),
    t("FE", "Wire the test-connection window and SSO sign-in messages",
      "Frontend plumbing for the test window (postMessage result with origin check), saving only after success, and the sign-in page "
      "messages for 'Ask your administrator for access' and provider outage. Done when: Vitest and Playwright tests pass "
      "(P3-S04-AC2, AC5).",
      4, acs=[2, 5], deps=["T07"]),
    t("SEC", "Review federation, domain enforcement and the break-glass account",
      "ASVS Level 3 review. Verifies CTL-07 (per-tenant SSO) and CTL-08 (Cognito hardening): subject-based matching, cross-tenant domain "
      "refusal, certificate handling, break-glass controls. Done when: findings closed (P3-S04-AC2, AC4, AC5, AC6).",
      4, acs=[2, 4, 5, 6], deps=["T06"]),
    t("DOC", "Write the chain SSO setup guide",
      "Admin guide for SAML and OIDC setup, group mapping, enforcement, break-glass account, and the Not verified Cognito limit on "
      "identity providers per pool. Done when: reviewed with a pilot chain's IT admin (P3-S04-AC1, AC3).",
      2, acs=[1, 3], deps=["T07"], agent=BE_AGENT),
    qa("Automate the chain SSO acceptance tests",
       "`apps/backend/tests/integration/test_chain_sso.py` with SAML and OIDC test providers in containers (tool choice needs approval) "
       "and `apps/web/tests/e2e/sso.spec.ts`: test sign-in shows attributes and save is blocked until it passes (AC1); a "
       "`sunrisehealth.in` user is sent to the provider and password sign-in is refused (AC2); mapped group gives the Whitefield "
       "Front-desk membership and an unmapped user gets no membership (AC3); a tenant B domain through tenant A's provider is refused and "
       "logged (AC4); provider down shows the message, existing sessions continue and the break-glass admin signs in (AC5); changes are "
       "audited with certificate fingerprints only (AC6). Done when: all pass.",
       12, deps=["T08", "T09", "T10"]),
)

story(
    "P3-S05",
    t("DB", "Seed the role catalogue and map Phase 1 roles for tenant 1",
      "Seed `platform.role_templates` with the 15 roles of P3-S05-AC1 and their permission codes (including `settings.write`), copied "
      "into each tenant's `roles` and `role_permissions` at onboarding; a data revision maps tenant 1's Phase 1 `staff_users.role` "
      "values to memberships (receptionist -> Front-desk executive, admin -> Branch admin) scoped to the whole tenant. Done when: "
      "P3-S05-AC1 catalogue and AC6 mapping hold.",
      6, acs=[1, 6], deps=["P3-S01-T03", "E01-S01-T01"]),
    t("BE", "Authorize every action by permission and tenant, branch or department scope",
      "`apps/backend/src/clinic/identity/app/access.py` `authorize(permission, scope)` used by application services: list queries are "
      "filtered to the caller's branches and departments; an object outside scope returns 404; a missing permission returns 403 "
      "`FORBIDDEN` and logs a security event. Department scopes apply once departments exist (E01-S03, R2). Done when: P3-S05-AC2 and AC3 "
      "pass.",
      8, acs=[2, 3], deps=["T01"]),
    t("BE", "Grant roles with scope rules and audit",
      "`PUT /api/v1/staff/{staff_id}/roles` (backend LLD 7.3, If-Match): nobody grants a role above their own or outside their own scope "
      "(a branch admin cannot grant Chain admin or another branch); platform-operator access is not grantable inside a tenant; audit "
      "`membership.granted` and `membership.revoked`. Step-up for role changes arrives with P3-S09 (R1). Done when: P3-S05-AC1 and AC4 "
      "pass.",
      6, acs=[1, 4], deps=["T02"]),
    t("BE", "Apply scope filters to the existing staff routes and return permissions in `/auth/me`",
      "Scope the Phase 1 staff routes (`api/routes_staff.py`, `routes_admin.py`, moving to context routers) through `Access`: today's "
      "appointments list only the caller's branches and an appointment of another branch by id returns 404; `GET /api/v1/auth/me` returns "
      "permissions and scopes for the UI. Done when: P3-S05-AC2 and AC5 (server side) pass.",
      6, acs=[2, 5], deps=["T02"]),
    t("FE", "Hide actions the user lacks permission for, and show 'no access' on direct URLs",
      "`RoleGate` and permission helpers in the shared gates (`apps/web/components/gates.tsx` moving to `packages/ui`): menus and buttons "
      "hidden without the permission; a typed URL to a protected page shows the 'no access' state; the server still refuses. Done when: "
      "Playwright tests cover hidden controls and the direct URL (P3-S05-AC5).",
      4, acs=[5], deps=["T04"]),
    t("FE", "Design role assignment with branch and department scope in staff settings",
      "`/settings/staff` role assignment (frontend LLD 12.5): role list, scope picker for whole hospital, branches or departments, "
      "disabled options the granter cannot give with the reason. Done when: axe passes and the screen is reviewed (P3-S05-AC1, AC4).",
      6, acs=[1, 4], deps=["T03"], agent=UI),
    t("SEC", "Review the authorization model and role-grant rules",
      "Builds the role-by-endpoint-by-scope authorization matrix and reviews it. Verifies CTL-15 (authorization on every endpoint, object "
      "and property) and CTL-11 (joiner, mover and leaver). Done when: findings closed (P3-S05-AC3, AC4).",
      3, acs=[3, 4], deps=["T03"]),
    t("DOC", "Document the role catalogue, scopes and the role-grant endpoint",
      "Add `PUT /api/v1/staff/{staff_id}/roles`, the 15 roles with their permissions, scope rules and the `FORBIDDEN` and 404 behaviour "
      "to `docs/api/staff-api.md` and the admin guide. Done when: reviewed (P3-S05-AC1, AC4).",
      2, acs=[1, 4], deps=["T03"], agent=BE_AGENT),
    qa("Automate the scoped-role acceptance tests",
       "`apps/backend/tests/integration/test_authorization_matrix.py` (generated from the matrix) and `apps/web/tests/e2e/roles.spec.ts`: "
       "assigning Front-desk at Whitefield stores role and scope with an audit row (AC1); that user lists only Whitefield appointments and "
       "a Koramangala id returns 404 (AC2); a role without `settings.write` gets 403 `FORBIDDEN` on `PATCH /api/v1/settings` with a security "
       "event (AC3); a branch admin granting Chain admin or another branch gets 403 and no tenant user can grant operator access (AC4); "
       "hidden menus and a refused direct URL (AC5); Phase 1 role mapping keeps access and the Phase 1 E6-S1 tests in "
       "`tests/integration/test_staff_api_admin.py` pass (AC6). Done when: all pass.",
       12, deps=["T05", "T06", "T07"]),
)
