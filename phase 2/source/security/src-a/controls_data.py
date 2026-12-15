"""Control catalogue (section 5). Tuple: id, group, name, what it does, type, enforced at, how tested, built by."""

from __future__ import annotations

from threats_data import a

GROUPS = [
    ("net", "s5-1", "5.1 Edge and network"),
    ("idn", "s5-2", "5.2 Identity and sessions"),
    ("authz", "s5-3", "5.3 Authorization and tenant isolation"),
    ("api", "s5-4", "5.4 Input, output and API"),
    ("ext", "s5-5", "5.5 Channels, webhooks, integrations, payments and voice"),
    ("data", "s5-6", "5.6 Data protection and privacy"),
    ("ai", "s5-7", "5.7 AI and agents"),
    ("files", "s5-8", "5.8 Files and documents"),
    ("log", "s5-9", "5.9 Logging, audit and detection"),
    ("sdlc", "s5-10", "5.10 Supply chain and delivery"),
    ("ops", "s5-11", "5.11 Operations, resilience and people"),
]

C = [
    # 5.1 Edge and network
    ("CTL-01", "net", "WAF and DDoS protection",
     "AWS WAF web ACLs on CloudFront (patient, console, ops, gateway and site hosts) and on the ALB: AWS managed rule "
     "groups for common exploits and known bad inputs, logging the rule ID but not the body ({{P1-S04}}); rate-based rules "
     "per IP and per path class, starting at 2,000 requests per 5 minutes per IP on <code>/api/auth/*</code> (Proposed, "
     "tuned from the first 30 days of traffic); an IP allowlist on the ops host only. Patient-facing hosts are not "
     "geo-blocked, because patients travel ({{P1-S04}} notes). A web ACL is also associated with the Cognito user pool "
     "(a web ACL can cover up to 100 user pools; WAF inspects 8 KB of body on ALB and 64 KB on Cognito (" +
     a("https://docs.aws.amazon.com/general/latest/gr/waf.html", "AWS") + ")). The ALB sits in private subnets and admits "
     "only CloudFront. Whether to buy AWS Shield Advanced is an open decision (section 14).",
     "P, D", "Edge", "Replay a known-bad request set in staging; load test the rate rules; a direct-to-origin request "
     "fails; an ops-host request from an unlisted IP gets 403.", ["P1"]),
    ("CTL-02", "net", "Distributed rate limits per tenant and identity",
     "Sliding-window counters in Valkey ({{ADR-210}}) keyed <code>t:{tenant}:{class}:{identity}</code> for login (by "
     "username and by client), OTP send and verify, patient messages (Phase 1 default 20 per minute then 60 s of "
     "silence, <code>clinic/agent/rate_limit.py:17-19</code>, enforced across replicas), each webhook provider, each "
     "staff session and each tenant's API (starting at 50 requests per second per tenant, Proposed, {{P2-S08}}). The "
     "client address is taken only from the entry the ALB appends to <code>X-Forwarded-For</code>, at a fixed trusted "
     "hop count, because <code>/api/*</code> reaches FastAPI through CloudFront and the ALB, not through a loopback "
     "rewrite (LLD decision FE-01). If Valkey is unreachable, each process falls back to a local limiter at 1/N of the "
     "tenant limit (N = replica count) and an alert fires within 5 minutes ({{P2-S08}}). Responses carry 429 problem "
     "details, <code>Retry-After</code> and rate-limit headers ({{ADR-222}}).",
     "P", "App, edge", "Rate-limit suite (section 13) including spoofed <code>X-Forwarded-For</code> and Valkey-down "
     "cases; noisy-neighbour test: tenant B's p95 stays within 10% while tenant A is throttled.",
     ["P2", "P3"]),
    ("CTL-03", "net", "Per-tenant quotas and plan entitlements",
     "Plan to features to limits ({{ADR-227}}) checked in the service layer: monthly allowances and hard daily caps for "
     "WhatsApp messages, SMS and OTP sends, AI tokens, voice minutes and concurrent calls. Reaching a hard cap stops "
     "the costly action and alerts the tenant and SlotSense operations: AI turns over budget get the button menu and a "
     "'Talk to staff' option ({{P6-S08}}); inbound patient messages over quota stay in the inbox and are processed in "
     "order, never dropped ({{P2-S08}}). Billing contacts are told at 80% of a monthly allowance.",
     "P, D", "App", "Unit tests on the limiter; integration test that drives a tenant to its cap.", ["P2", "E05"]),
    ("CTL-04", "net", "Network segmentation and private connectivity",
     "ECS tasks in private subnets with no public IP; the ALB is the only public HTTP entry. LiveKit EC2 hosts in their "
     "own subnet and security group exposing only SIP, RTP and TURN ports, with SIP admitted only from carrier IPs. "
     "Supabase over AWS PrivateLink (Team plan and above, same Region, Postgres only (" +
     a("https://supabase.com/docs/guides/platform/privatelink", "Supabase") + ")) plus Supabase network restrictions to "
     "our egress IPs. HIS connections over a site-to-site VPN or private link per tenant; database ports are never "
     "opened to the internet. Langfuse, Open Integration Engine and admin UIs are internal only. VPC endpoints for S3, "
     "SQS, KMS, Secrets Manager and CloudWatch !!NV!! (per-service endpoint availability in ap-south-1 not checked).",
     "P", "Infra", "IaC scan rules; quarterly external port scan; reachability tests from outside the VPC.",
     ["P1", "E04"]),
    ("CTL-05", "net", "SSRF-safe egress",
     "One shared outbound HTTP client for every server-side fetch: HTTPS only; resolve then connect with address checks "
     "(deny private, loopback, link-local including <code>169.254.169.254</code>, IPv6 unique-local and mapped forms); "
     "no redirect to another host; size and time limits. Network egress is allowlisted by domain (HLD 5.6: AWS Network "
     "Firewall Proposed, with an egress proxy as fallback; its availability in Mumbai is !!NV!!): gateway and worker "
     "reach Meta, Telegram, payment gateways, ABDM, the SMS provider, Vertex and Google STS; connector workers reach only "
     "the tenant's registered HIS hosts, added per connector and never by wildcard. Media is downloaded only by provider "
     "media ID through the provider API, never from a URL in a payload. Tenant-entered URLs are refused when not HTTPS "
     "or when they resolve to a private or link-local address, and the resolved address is checked again at every "
     "delivery ({{E04-S08}}). Phase 1 had no server-side fetch of user URLs "
     "(<code>docs/security/security-review.md:30</code>).",
     "P", "App, infra", "SSRF test set (section 13): metadata IP, DNS rebinding, redirects, decimal and IPv6 forms.",
     ["P4", "E04"]),
    ("CTL-06", "net", "TLS everywhere",
     "TLS 1.2 or later at CloudFront and the ALB, HSTS on every web app (Phase 1 left HSTS to the TLS terminator, "
     "<code>apps/web/next.config.ts:22-24</code>). Database connections use verify-full with the Supabase CA, and "
     "production refuses disabled or unverified TLS (Phase 1 <code>clinic/db/session.py:19-34</code>); Supabase SSL "
     "enforcement switched on (off by default (" +
     a("https://supabase.com/docs/guides/platform/ssl-enforcement", "Supabase") + ")). Certificate verification on every "
     "provider call. SIP over TLS with SRTP where the carrier supports it (LiveKit secure trunking is off by default (" +
     a("https://docs.livekit.io/telephony/features/secure-trunking/", "LiveKit") + "); the page is written for LiveKit "
     "Cloud, and support on self-hosted SIP is !!NV!!).",
     "P", "Infra, app", "TLS scan of public endpoints; Phase 1 <code>tests/unit/test_db_tls.py</code>; config check of "
     "Supabase SSL enforcement.", ["P1"]),
    # 5.2 Identity and sessions
    ("CTL-07", "idn", "Cognito staff sign-in with enforced MFA and per-tenant SSO",
     "Cognito user pool in ap-south-1 with managed login ({{ADR-206}}). Every local user enrols MFA before reaching any "
     "page: a passkey, or a password plus email OTP on a device that cannot hold a passkey; TOTP and SMS factors are not offered, "
     "because a multi-Region replica cannot verify TOTP (" +
     a("https://docs.aws.amazon.com/cognito/latest/developerguide/user-pool-multi-region.html", "AWS") + "; "
     "{{P3-S02}}, LLD decision FE-04a). Five wrong codes in a row block sign-in for 15 minutes. Each chain's SAML or OIDC "
     "IdP maps 1:1 to its own app client, as AWS recommends (" +
     a("https://docs.aws.amazon.com/cognito/latest/developerguide/multi-tenancy-security-recommendations.html", "AWS") +
     "); federated users are matched by provider and subject, and password sign-in is refused for a domain that has SSO "
     "({{P3-S04}}). The tenant comes from the app client and our membership table, never from an email domain or token "
     "claim alone. Chains on SSO enforce MFA at their own IdP (onboarding checklist) and keep one Cognito-local "
     "break-glass admin with MFA. Named accounts only.",
     "P", "Infra, app, process", "E2E login with and without MFA; MFA report shows 0 staff without MFA; negative test: a "
     "user of tenant B's domain on tenant A's provider is refused and logged.", ["P3"]),
    ("CTL-08", "idn", "Cognito hardening",
     "No custom tenant or role attributes; write permission removed from every app client for every attribute the app "
     "does not need to write; refresh-token rotation on; access and ID tokens at short lifetimes (Cognito allows 5 "
     "minutes to 1 day (" + a("https://docs.aws.amazon.com/cognito/latest/developerguide/quotas.html", "AWS") + ")); "
     "tokens revoked at logout; client secrets in Secrets Manager with rotation; whether to buy the Plus plan's threat "
     "protection for local users is an open decision (section 14), because it does not evaluate federated users; Cognito "
     "quotas, which all tenants share per Region, are monitored.",
     "P, D", "Infra", "IaC policy test: no app client with default write-all; API test that "
     "<code>UpdateUserAttributes</code> on a protected attribute fails.", ["P3"]),
    ("CTL-09", "idn", "Server-side staff sessions with cookie and CSRF",
     "The backend is a confidential OIDC client using the authorisation-code flow with PKCE; a callback whose "
     "<code>state</code> or <code>nonce</code> does not match, or whose code was already used, fails with 400 and logs "
     "<code>login.callback_rejected</code> ({{P3-S01}}). It exchanges the code, validates the ID token once, checks "
     "membership and creates its own opaque session; no Cognito token reaches the browser and the backend keeps none "
     "(LLD decision FE-04); only the SHA-256 of the session token is stored (Phase 1 "
     "<code>clinic/services/staff_auth.py:99-100,202-208</code>). Cookie HttpOnly, SameSite=Lax, path <code>/</code>, and "
     "Secure in every deployed environment (Phase 1 sets Secure only when <code>ENV=production</code>, "
     "<code>clinic/api/routes_auth.py:56-63</code>). CSRF token = HMAC of the session token, required in "
     "<code>X-CSRF-Token</code> on every write (<code>clinic/api/deps.py:60-66</code>, "
     "<code>staff_auth.py:103-108</code>). 60 minutes idle and 12 hours absolute (<code>staff_auth.py:42-43</code>); "
     "background polls do not extend a session (<code>deps.py:55-57</code>). Sessions are bound to one tenant and "
     "membership; switching tenant issues a new session context and CSRF token ({{P2-S02}}). Sessions are revoked on "
     "logout, role change, MFA reset, membership removal and IdP deprovisioning, effective on every replica within 60 s "
     "({{NFR-SEC-2}}, {{P3-S06}}). The API never accepts a bare JWT for staff.",
     "P", "App", "Phase 1 tests carried forward (<code>docs/security/threat-model.md:39</code>); new tests for tenant "
     "binding and the Secure flag in staging.", ["P3"]),
    ("CTL-10", "idn", "Step-up authentication for high-risk actions",
     "A fresh MFA within the last 5 minutes before every high-risk action: patient-data export, erasure approval, role "
     "or scope change, channel or connector binding change, refund, bulk message send and operator-grant approval. "
     "Otherwise the API returns 401 with problem code <code>STEP_UP_REQUIRED</code> (backlog <code>step_up_required</code>), nothing changes, and the action "
     "continues after MFA without re-entering the form; one step-up covers further actions for 5 minutes "
     "({{P3-S09}}). Prescription signing ({{E15-S02}}) and document approval ({{E21-S02}}) use the same window. Users of a "
     "chain's own IdP are sent back through it with forced re-authentication. Each attempt is audited as "
     "<code>auth.step_up</code> with no code or personal data. CI fails a new endpoint that changes roles, exports "
     "data, moves money or deletes data unless it is marked step-up protected or carries a written exemption. The "
     "session records the time of the last strong authentication. Forcing re-authentication through Cognito or IdP "
     "parameters such as <code>max_age</code> or <code>prompt=login</code> is !!NV!!.",
     "P", "App", "Authorization matrix (section 13) includes step-up cases; the CI route check; E2E for each listed "
     "action.", ["P3", "E15", "E21"]),
    ("CTL-11", "idn", "Joiner, mover and leaver controls",
     "Memberships carry role plus branch or department scope and are granted only by an admin of equal or higher rank. "
     "Nobody in a tenant can grant platform-operator access ({{P3-S05}}). Leavers: 'Offboard' deactivates the membership, "
     "revokes sessions and disables the Cognito user within 60 s; a sync every 5 minutes (Proposed) catches users "
     "disabled directly in Cognito; an SSO user the IdP no longer returns loses access within 15 minutes; accounts "
     "without sign-in for 90 days (Proposed) are suspended ({{P3-S07}}). Inbound SCIM in Cognito is !!NV!!. Quarterly "
     "access review per tenant ({{E02-S12}}); platform operator accounts reviewed monthly (Proposed).",
     "P, D, C", "App, process", "Integration test that offboarding ends sessions within 60 s; dormant-account job test; "
     "review records kept as evidence.", ["P3", "E02"]),
    ("CTL-12", "idn", "Patient identity: verified channel, two identifiers, picker",
     "Identity is the verified channel identity (WhatsApp <code>wa_id</code> on the tenant's number, Telegram user, "
     "caller number as a hint only) plus full name and full date of birth confirmed before every booking and check-in "
     "(NABH COP.1.b, {{E07-S01}}), chosen from a picker, never from free text ({{ADR-207}}). A person ID injected into a "
     "Flow or API call that belongs to another account is refused with 404 and audited as "
     "<code>security.idor_attempt</code> ({{E06-S03}}). Family links need the account holder's consent; an adult's "
     "reports need that person's own OTP or a delegation they approved ({{E15-S08}}). Voice: two failed date-of-birth "
     "answers end disclosure and offer a transfer to staff; identity is never established by voice alone "
     "({{E11-S03}}). Phase 1 already accepts only the sender's own contact "
     "(<code>docs/security/threat-model.md:36</code>). Re-verification after a channel change or long inactivity "
     "(Proposed).",
     "P", "App", "E06, E07 and E11 acceptance tests; family mix-up scenarios in the red-team suite (section 13).",
     ["E06", "E07", "E11", "P8"]),
    ("CTL-13", "idn", "OTP service controls",
     "One policy for every patient OTP ({{P8-S03}}, also {{E11-S03}}, {{E15-S04}}): 6-digit code, valid 5 minutes, "
     "single use, sent to the phone on record by a WhatsApp authentication template with SMS as fallback; after 3 wrong "
     "attempts the code is invalidated and new codes are blocked for 15 minutes; at most 5 codes per number per hour "
     "(the widget refuses a sixth with 429 and <code>Retry-After</code>, {{E03-S07}}). The code is bound to purpose, "
     "person, tenant and target object, stored only as an HMAC and verified only on the server. OTP events carry no code "
     "value and only the last 4 digits of the phone ({{NFR-PRIV-8}}). A correct code sets a host-only patient session "
     "cookie bound to the tenant and account holder, 30 minutes idle and 2 hours absolute (Proposed). Send caps also apply per client and per "
     "tenant (Proposed).",
     "P, D", "App", "Brute-force test asserts the invalidation and the 15-minute block; send-cap test; log scan for OTP "
     "values.", ["P8", "E15", "E11"]),
    ("CTL-14", "idn", "Platform operator access model",
     "Separate Cognito pool for SlotSense operators with MFA (passkeys Proposed). <code>apps/ops</code> answers only "
     "SlotSense office and VPN addresses; WAF refuses others ({{P3-S08}}). No standing access to tenant personal data: "
     "support and billing views show platform data only. Access to a tenant needs a reason and a ticket ID, a second "
     "operator's approval (nobody approves their own request) and gives a grant of at most 2 hours (Proposed), read-only "
     "by default; write scope needs the tenant's chain admin to approve it in the staff console ({{P3-S08}}). The "
     "console is bannered 'SlotSense support access'. No \"log in as\" feature. Every action carries "
     "<code>actor_type = platform_operator</code>, the grant and ticket IDs, and appears in the tenant's own activity "
     "log and privacy centre; the tenant's DPO and chain admin are emailed when a grant starts ({{ADR-225}}). "
     "Emergency access without a second approver is break-glass ([[CTL-67]]).",
     "P, D", "App, process", "Authorization matrix includes operator roles; self-approval returns 403; test that "
     "operator access appears in the tenant's audit view; expired grant returns 401.", ["P3", "E05"]),
    # 5.3 Authorization and tenant isolation
    ("CTL-15", "authz", "Authorization on every endpoint, object and property",
     "Deny by default: every route declares a policy dependency (role, scope, entitlement), and a CI test enumerates the "
     "FastAPI routes and fails on any route without one. Object checks in the service layer: the object's tenant, branch "
     "or department scope and, for patients, the account-holder and person links. Property checks: response models per "
     "role (masked phone and date of birth in lists) and write models per role. Objects of another tenant, or of another "
     "branch or department outside the caller's scope in the same tenant, return 404, never 403, so existence is not "
     "revealed ({{P3-S05}}, {{P2-S10}}); a role that lacks the permission gets 403 "
     "<code>forbidden</code> and a security event is logged. The UI hides what a role cannot do, but the server is the "
     "enforcement point. Agent tools and jobs use the same service-layer checks. Phase 1 basis: "
     "<code>require_admin</code> (<code>clinic/api/deps.py:70-73</code>) and the session-built tool context "
     "(<code>clinic/agent/tools.py:43-49</code>).",
     "P", "App", "Authorization matrix test (section 13); object-level tests in the isolation suite.",
     ["P2", "P3", "P8"]),
    ("CTL-16", "authz", "FORCE RLS with a non-owner application role",
     "Every tenant table has <code>tenant_id uuid not null</code>, <code>ENABLE</code> and <code>FORCE ROW LEVEL "
     "SECURITY</code>, and policies <code>USING</code> and <code>WITH CHECK</code> on <code>tenant_id = "
     "current_setting('app.tenant_id')::uuid</code> ({{ADR-204}}, {{P2-S04}}). PostgreSQL: superusers and roles with "
     "<code>BYPASSRLS</code> always bypass row security, and table owners normally bypass it unless the table is set to "
     "<code>FORCE ROW LEVEL SECURITY</code>; with RLS on and no policy, nothing is visible (" +
     a("https://www.postgresql.org/docs/current/ddl-rowsecurity.html", "PostgreSQL docs, fetched 12 Dec 2026") + "). "
     "The app role <code>clinic_app</code> has <code>NOBYPASSRLS</code>, owns no table, view or function, and has DML "
     "grants only (as <code>apps/backend/migrations/versions/0001_baseline.py:355-363</code>); the migrator role is used "
     "only by the migration job. Globally unique Phase 1 constraints become unique per tenant. This replaces Phase 1's "
     "permissive policy <code>USING (true) WITH CHECK (true)</code> "
     "(<code>apps/backend/migrations/versions/0001_baseline.py:370-374</code>). A schema lint fails CI if any tenant "
     "table lacks <code>tenant_id</code>, forced RLS or policies.",
     "P", "DB", "Database-level isolation tests and schema lint (section 13).", ["P2"]),
    ("CTL-17", "authz", "Tenant context fails closed",
     "The tenant is resolved only from the staff session's membership or the inbound channel binding ([[CTL-30]]); never "
     "from request bodies, client headers or model output; a header or body naming another tenant is ignored and logged "
     "as <code>tenant_override_attempt</code> ({{P2-S02}}). It is set with <code>SET LOCAL</code> (transaction-scoped) "
     "at the start of every transaction; with no tenant set, the policies' helper raises SQLSTATE 42501, so reads and "
     "writes fail instead of returning an empty result ({{P2-S02}} AC3; data LLD 2.4) and the request ends "
     "with problem code <code>tenant_context_missing</code>. Unrouted channel identities get a 200 to the provider, "
     "nothing is stored and an alert fires above 10 in 5 minutes ({{P2-S03}}). Queue messages carry a mandatory "
     "<code>tenant_id</code> attribute that must match the payload; a message without one goes to the DLQ with reason "
     "<code>missing_tenant</code>; workers open one tenant-scoped transaction per message; the scheduler runs one "
     "transaction per tenant ({{P2-S09}}). asyncpg statement caching is off in "
     "transaction pooling, which does not support prepared statements (" +
     a("https://supabase.com/docs/guides/database/connecting-to-postgres", "Supabase") + ").",
     "P", "App, DB", "Concurrency test with two tenants on one pool; job tests with a missing or mismatched tenant.",
     ["P2", "P4"]),
    ("CTL-18", "authz", "Tenant-namespaced keys in every store",
     "One key builder per store, and a lint rule that rejects hand-built keys: Valkey <code>t:{tenant}:...</code>; S3 "
     "<code>tenants/{tenant}/{context}/{uuid}</code> with task-role IAM conditions on the prefix; SQS "
     "<code>tenant_id</code> attribute; vector chunks with <code>tenant_id</code> and RLS; LangGraph threads "
     "<code>tenant_id:conversation_id</code>; tenant ID on every log record and trace; in-process memory keyed by tenant "
     "and person.",
     "P", "App", "Per-store cases in the isolation suite (section 13); static lint in CI.", ["P2", "P5", "P6"]),
    ("CTL-19", "authz", "Tenant-safe analytics",
     "Materialized views always carry <code>tenant_id</code>; the app role has no direct SELECT on them; reads go through "
     "tenant-filtered functions or security-invoker views ({{ADR-226}}). Embedded BI receives rows scoped on the server "
     "for one tenant. Counts of patients below 5 are suppressed in chain analytics (Proposed threshold).",
     "P", "DB, app", "Analytics cases in the isolation suite (section 13).", ["E22"]),
    ("CTL-20", "authz", "Dedicated (silo) tenant option",
     "The tenant catalog routes a tenant to a dedicated Supabase project, or to Amazon RDS or Aurora in Mumbai with a KMS "
     "customer-managed key where a contract requires one ({{ADR-205}}, {{P2-S11}}); same code and migrations. Supabase "
     "documents no customer-managed keys (" + a("https://supabase.com/security", "Supabase") + "; residual risk in "
     "section 14).",
     "P", "Infra, app", "Isolation suite runs against a silo tenant; routing tests.", ["P1", "P2"]),
    # 5.4 Input, output and API
    ("CTL-21", "api", "Input validation on every boundary",
     "Pydantic 2 models with <code>extra=\"forbid\"</code>, strict types, lengths and enums for every API, webhook and "
     "tool input; zod schemas in the Next.js apps mirror them for usability but are not trusted. Server-set fields "
     "(<code>tenant_id</code>, status, amount, verification flags) are never accepted from clients. Message length "
     "limit (Phase 1: 1,000 characters, <code>clinic/conversation/service.py:39</code>). Validation errors name fields "
     "only, never values (<code>clinic/api/app.py:65-72</code>). Third-party responses are parsed with schemas too. One "
     "standard for every boundary ({{P7-S10}}): a request with an unknown field, a wrong type or an out-of-range value "
     "gets 422 problem details naming the field and writes nothing; a signed webhook whose payload breaks the "
     "provider's schema is stored as <code>rejected_schema</code>, acknowledged so the provider stops retrying, and "
     "alerted; uploads failing type or size checks are rejected before storage.",
     "P", "App", "Schema unit tests; fuzzing (section 13); the P7-S10 build checks.", ["P2", "P7"]),
    ("CTL-22", "api", "Output encoding, CSP and security headers",
     "React escaping and no <code>dangerouslySetInnerHTML</code> (Phase 1 code search, "
     "<code>docs/security/threat-model.md:42</code>). Chat and AI output rendered as plain text with links allowed only "
     "to the tenant's domains. API headers: <code>nosniff</code>, <code>no-referrer</code>, <code>default-src 'none'; "
     "frame-ancestors 'none'</code>, <code>no-store</code> (<code>clinic/api/app.py:40-45</code>). Web apps: CSP, "
     "<code>X-Frame-Options: DENY</code>, COOP, Permissions-Policy (<code>apps/web/next.config.ts:26-49</code>). "
     "Phase 1 accepted <code>'unsafe-inline'</code> scripts for a single clinic only "
     "(<code>docs/security/security-review.md:44</code>); <code>apps/patient</code> and <code>apps/ops</code> use a "
     "nonce-based CSP without it on sensitive routes, with no third-party runtime requests and 0 CSP violations in E2E "
     "({{ADR-221}}, {{P8-S01}}). The LLD keeps a static CSP for <code>apps/web</code>, so the staff console would keep "
     "<code>'unsafe-inline'</code> scripts once it faces the internet: a residual risk with a decision in section 14.",
     "P", "App, edge", "Header assertions in E2E; CSP reports in staging; DAST (section 11).", ["P8", "P1"]),
    ("CTL-23", "api", "Parameterised SQL; no personal data in database metadata",
     "Bound parameters only, and SQL errors never carry bound values (<code>hide_parameters=True</code>, "
     "<code>clinic/db/session.py:57</code>). No personal data in SQL text, identifiers, comments, "
     "<code>application_name</code> or error messages we raise; <code>log_statement</code> off for app roles; no pgaudit "
     "on tables with personal data. This is the main mitigation for Supabase's EU-stored platform logs.",
     "P", "App, DB", "Phase 1 <code>test_engine_hides_sql_parameters_in_errors</code>; a test that captured SQL text "
     "contains no literal values; config check of <code>log_statement</code>.", ["P2", "P1"]),
    ("CTL-24", "api", "Idempotency, concurrency and integrity constraints",
     "<code>Idempotency-Key</code> on creating, money and booking POSTs, stored per tenant; ETag and If-Match for "
     "updates ({{ADR-222}}). Database constraints keep double booking impossible (Phase 1 partial unique index and "
     "exclusion constraint, <code>docs/security/threat-model.md:48</code>); per-patient limits under row locks "
     "(<code>docs/security/security-review.md:22</code>). Webhook handlers are idempotent by event ID.",
     "P", "App, DB", "Phase 1 parallel-booking tests; idempotency replay tests.", ["P2", "P4", "E19"]),
    ("CTL-25", "api", "API inventory and environment hygiene",
     "The OpenAPI 3.1 document generated from FastAPI is the inventory; CI diffs it and fails on undocumented route "
     "changes. Interactive docs only in development (<code>clinic/api/app.py:128-130</code>). Routes versioned under "
     "<code>/v1</code>; Phase 1 routes retired or mapped. Dev and staging hold synthetic data only and live in separate "
     "AWS accounts.",
     "P, D", "App, process", "CI OpenAPI diff; the DAST crawl is compared with the inventory.", ["P1", "P7"]),
    ("CTL-26", "api", "Limits on sensitive business flows",
     "Slot holds expire and are capped per identity and per tenant; pay-to-confirm holds last the tenant window "
     "(default 15 minutes, which Razorpay's 15-minute minimum link expiry also sets as the floor, {{E19-S02}}); Phase 1 "
     "limits (3 upcoming bookings, 1 per doctor per day, <code>docs/security/security-review.md:22</code>) become tenant "
     "settings; waitlist offers go to batches of 3 with a 15-minute expiry and stop 60 minutes before the slot (tenant "
     "settings, {{E14-S04}}), and only an explicit Accept on the full summary books; ratings come only from completed "
     "visits, are off in public by default and never sort or badge doctors ({{E18-S08}}); the web widget needs an OTP "
     "before it holds a slot ({{E03-S07}}); alerts on hold and no-show spikes (Proposed).",
     "P, D", "App", "Abuse scenarios (section 13).", ["E14", "E18", "E19", "P8"]),
    ("CTL-27", "api", "Error handling and dependency resilience",
     "RFC 9457 problem details with stable codes ({{ADR-222}}); no stack traces to clients (Phase 1 generic 500, "
     "<code>clinic/api/app.py:152-159</code>); authorization and validation failures fail closed; timeouts, jittered "
     "retries and circuit breakers on Meta, Razorpay, ABDM, Vertex and HIS calls; bounded readiness probe (Phase 1 5 s, "
     "<code>clinic/api/app.py:39</code>).",
     "P, C", "App", "Handler unit tests; fault-injection tests in staging (section 13).", ["P2", "P4"]),
    # 5.5 Channels, webhooks, integrations, payments and voice
    ("CTL-28", "ext", "Inbound webhook signature verification",
     "Verified on the raw body before parsing, with constant-time comparison, in every environment. WhatsApp: "
     "<code>X-Hub-Signature-256</code>, HMAC-SHA256 with the App Secret (" +
     a("https://developers.facebook.com/docs/graph-api/webhooks/getting-started", "Meta") + "); optional mTLS with "
     "Meta's client certificate. WhatsApp Flows (served by the api process on the hooks host, not the gateway; LLD BE-21): "
     "RSA-OAEP-SHA256 key unwrap and AES-GCM, plus the signature; HTTP 421 on "
     "decryption failure (" + a("https://developers.facebook.com/documentation/business-messaging/whatsapp/flows/guides/"
     "whatsapp-business-encryption/", "Meta") + "). Razorpay: <code>X-Razorpay-Signature</code>, HMAC-SHA256 with the "
     "webhook secret over the unparsed body (" + a("https://razorpay.com/docs/webhooks/validate-test/", "Razorpay") +
     "). HIS webhooks: HMAC with a per-tenant secret. Telegram webhook secret token and the ABDM callback "
     "authentication mechanism are !!NV!! (ABDM's official V3 docs were unreachable).",
     "P", "App (gateway)", "Webhook signature tests (section 13).", ["P4", "E03", "E19", "E04", "E08"]),
    ("CTL-29", "ext", "Replay window and idempotent webhook inbox",
     "<code>webhook_inbox</code> is unique on provider plus provider event ID (Razorpay <code>x-razorpay-event-id</code>, "
     "WhatsApp message and status IDs) ({{ADR-209}}). Events older than the provider's retry horizon (Meta up to 7 days, "
     "Razorpay 24 hours) are rejected where a timestamp exists; deduplication records are kept at least 8 days (Proposed, "
     "longer than Meta's 7-day retry window). The gateway acknowledges within 2 s at p99 ({{NFR-PERF-5}}; Razorpay "
     "expects an answer within 5 seconds), stores the payload encrypted with the tenant's key, answers 401 and stores "
     "nothing on a bad signature (alert above 20 failures in 5 minutes from one source), and answers 503 when the "
     "database is down so the provider retries ({{P4-S04}}). Processing is asynchronous; handlers are state transitions "
     "that ignore repeats and apply payment events in gateway-timestamp order ({{E19-S03}}).",
     "P", "App, DB", "Replay and duplicate cases (section 13).", ["P4", "E19"]),
    ("CTL-30", "ext", "Channel and facility binding to a tenant",
     "The tenant catalog maps each inbound identity to exactly one tenant: WhatsApp <code>phone_number_id</code> from "
     "Embedded Signup v4, Telegram bot ID, telephone numbers, ABDM <code>X-HIP-ID</code> to facility to tenant, payment "
     "account to tenant. Unknown identities are dropped and alerted. Bindings change only through onboarding with "
     "step-up ([[CTL-10]]), a second person's check and a test message.",
     "P, D", "App, process", "Binding cases in section 13; onboarding checklist evidence.", ["E03", "E05", "E08", "P4"]),
    ("CTL-31", "ext", "Signed outbound webhooks",
     "HMAC-SHA256 over timestamp and body with a per-subscription secret, an event ID header, HTTPS only, destination "
     "checked by [[CTL-05]] when saved and when sent, payload limited to the subscription's scope, retries with backoff "
     "and a dead-letter queue.",
     "P", "App", "Contract tests; SSRF cases (section 13).", ["E04"]),
    ("CTL-32", "ext", "Integration and gateway credentials",
     "Per-tenant credentials envelope-encrypted with KMS in Postgres ({{ADR-212}}) and decrypted only inside the worker "
     "that uses them; audit rows record a key version, never a value ({{E04-S02}}). Razorpay through the OAuth "
     "Technology Partner model: hospitals' API keys are never asked for or stored; the connect flow carries a "
     "single-use <code>state</code> bound to the user's session, and a missing, reused or foreign state stores nothing "
     "and logs <code>payments.oauth_state_invalid</code>; tokens are envelope-encrypted, never returned by any API, and "
     "refreshed at least 7 days before the roughly 90-day expiry; <code>account.app.authorization_revoked</code> "
     "disconnects the tenant within 1 minute ({{E19-S01}}, " +
     a("https://razorpay.com/docs/partners/technology-partners/onboard-businesses/integrate-oauth/", "Razorpay") +
     "). WhatsApp business tokens from Embedded Signup v4, per tenant, encrypted. Least scopes; never shown in the UI "
     "after saving; never logged; rotation runbook.",
     "P", "App, infra", "Encryption round-trip tests; database-dump inspection shows ciphertext; log scan.",
     ["E04", "E19", "E03"]),
    ("CTL-33", "ext", "HL7 v2, FHIR and Open Integration Engine hardening",
     "HL7 v2: escape delimiter characters using the message's encoding characters, validate against message profiles, "
     "reject unexpected segments. Open Integration Engine built from v4.7.0 or later source, which rejects DOCTYPE in the "
     "strict HL7 XML parser, has no default admin and needs 15-character passwords (" +
     a("https://github.com/OpenIntegrationEngine/engine/releases/tag/v4.7.0", "OIE") + "); its admin UI is private. "
     "FHIR R4 per the NRCeS profiles ({{ADR-220}}) with an allowlist "
     "of resources and elements per use case; responses schema-validated; mapping changes reviewed.",
     "P", "App, infra", "HL7 injection vectors; FHIR contract tests; image scan.", ["E04"]),
    ("CTL-34", "ext", "ABDM integration controls",
     "Client ID and secret in Secrets Manager; gateway session token cached and refreshed before its roughly 20-minute "
     "expiry; <code>X-CM-ID</code> per environment (" + a("https://github.com/NHA-ABDM/ABDM-wrapper", "NHA ABDM-wrapper") +
     "). Every callback's <code>X-HIP-ID</code> is checked against the facility binding ([[CTL-30]]). Fidelius exactly as "
     "implemented by NHA: a fresh Curve25519 key pair and 32-byte nonce per transfer, HKDF-SHA256, AES-256-GCM. Callbacks "
     "accepted only from the ABDM gateway (source restriction !!NV!!). ABHA OTP flows rate-limited ([[CTL-13]]). No "
     "Aadhaar number is stored.",
     "P", "App", "Sandbox functional tests for M1; WASA (section 11).", ["E08"]),
    ("CTL-35", "ext", "Payment integrity",
     "Amount and currency computed on the server from the fee master, in integer paise; the payment intent is stored "
     "before the link is created, with an <code>Idempotency-Key</code> (same key, different amount returns 409); pages "
     "show the amount from the intent, never from the URL ({{P8-S06}}). An appointment moves from "
     "<code>pending_payment</code> to <code>booked</code> only on a verified webhook whose amount and reference match the "
     "intent; a mismatch raises an <code>amount_mismatch</code> gap for finance ({{E19-S02}}, {{E19-S03}}, "
     "{{ADR-218}}). A capture that arrives after the hold expired confirms the booking if the slot is still free, "
     "otherwise starts a full refund automatically ({{E19-S03}}). A status poller every 15 "
     "minutes covers lost webhooks and alerts when a tenant has open intents but no verified webhook for 1 hour. The "
     "agent only sends links and reports stored status. Refunds go only to the original payment method, with no field "
     "for another account; refunds outside the tenant's rule wait for a Finance manager; total refunded never exceeds "
     "the capture; AI never initiates or approves a refund ({{E19-S07}}). Daily reconciliation of gateway, appointment "
     "and HIS receipt ({{E19-S08}}). Money settles only to the hospital's own merchant account; no Route or pooled "
     "collection.",
     "P, D, C", "App, process", "E19 acceptance tests; amount-tamper tests; reconciliation report review.",
     ["E19", "P8"]),
    ("CTL-36", "ext", "Voice channel controls",
     "Caller number is a hint, never identity: reading booking details needs name and date of birth; changing the "
     "contact number, family members or all bookings needs the policy OTP ([[CTL-13]]) sent to the registered number; "
     "no voice biometrics ({{E11-S03}}). The voice agent gets patient-scope tools only. A deterministic filter on every "
     "transcript chunk triggers the emergency path within 1 s: the caller is told to dial 108 or 112 and is "
     "warm-transferred to the casualty desk; the platform never dials 108 or 112 itself ({{E11-S04}}). The first prompt "
     "says the caller is speaking to the hospital's AI assistant and that calls are recorded ({{E11-S01}}); contact-centre "
     "queues play the tenant's recording notice ({{E12-S03}}). Recordings and transcripts live in S3 Mumbai with SSE-KMS "
     "under the tenant prefix, with tenant retention (default 90 days, Proposed, {{E11-S08}}); playback needs "
     "<code>calls.recording.play</code>, uses a 5-minute URL and is audited. Indian speech-to-text and text-to-speech by "
     "default ({{ADR-217}}). SIP trunks restricted by source IP and number, TLS and SRTP where supported; outbound calls "
     "only from the hospital's own numbers whose caller IDs and AI-voice use are declared on DLT through its operator "
     "({{E11-S07}}); outbound dial plan limited to Indian numbers of the tenant's patients; per-tenant concurrent-call "
     "caps; LiveKit API keys in Secrets Manager.",
     "P, D", "App, infra", "Voice scripts in the red-team suite and the voice emergency eval set (section 13); SIP "
     "exposure scan.", ["E11", "E12"]),
    ("CTL-37", "ext", "Patient message hygiene",
     "Templates approved per tenant; notifications carry the minimum (\"Your report is ready\" plus a link to an OTP "
     "page), never test names or diagnoses; departments a tenant flags as sensitive use neutral wording; links only on "
     "the tenant's verified domain; payment links only gateway-hosted; email sent with DKIM, SPF and DMARC on the sending "
     "domain (setup !!NV!!); patients are told how the hospital contacts them.",
     "P", "App, process", "Template lint (no clinical fields in sensitive templates); E2E checks.",
     ["E03", "E14", "E15", "E17"]),
    # 5.6 Data protection and privacy
    ("CTL-38", "data", "Encryption at rest",
     "Supabase AES-256 at rest (" + a("https://supabase.com/security", "Supabase") + "); S3 SSE-KMS with S3 Block Public "
     "Access at account level; EBS, ElastiCache, SQS and CloudWatch Logs encrypted with KMS keys; backups encrypted.",
     "P", "Infra", "IaC policy checks; Security Hub controls.", ["P1"]),
    ("CTL-39", "data", "Field-level envelope encryption and per-tenant blind indexes",
     "Per-tenant data keys wrapped by KMS encrypt the most sensitive columns in the app before they reach Postgres: "
     "phone numbers, email addresses, postal addresses, ABHA numbers and addresses, UHIDs, clinical text, message bodies, "
     "transcripts, identity-document images and integration credentials ({{ADR-212}}; HLD 8.4). "
     "Exact lookup (phone, ABHA, UHID) uses HMAC blind indexes keyed per tenant, so the same value gives different indexes "
     "in different tenants. A phone number of a patient or account holder is stored as <code>phone_ct</code> (ciphertext), "
     "<code>phone_bidx</code> (blind index) and <code>phone_last4</code> (display), never in plain text ({{E06-S01}}). "
     "Destroying key material to erase data (crypto-shredding) where the design allows (Proposed).",
     "P", "App", "Unit tests; database-dump inspection; cross-tenant index test.", ["P2"]),
    ("CTL-40", "data", "Secrets management",
     "Platform secrets in AWS Secrets Manager, injected into ECS tasks at start (mechanism detail !!NV!!), never in images "
     "or the repository. Vertex through workload identity federation with no stored Google key, restricted by an "
     "attribute condition on our task-role ARN (" +
     a("https://docs.cloud.google.com/iam/docs/workload-identity-federation-with-other-clouds", "Google") + "). Rotation "
     "schedules. Phase 1 credentials shared in chat must be rotated before R0 "
     "(<code>docs/security/security-review.md:40</code>).",
     "P, C", "Infra", "Secret scanning ([[CTL-61]]); configuration tests.", ["P1", "P6"]),
    ("CTL-41", "data", "Key management",
     "Key administrators separated from key users; per-process grants; multi-Region keys created from the start for DR "
     "(an existing single-Region key cannot be converted (" +
     a("https://docs.aws.amazon.com/kms/latest/developerguide/multi-region-keys-overview.html", "AWS") + ")); per-tenant "
     "keys for silo tenants, customer-managed where contracted; rotation; alerts on key-policy changes, disabling and "
     "scheduled deletion.",
     "P, D", "Infra", "IaC review; alert test.", ["P1"]),
    ("CTL-42", "data", "Residency and data minimisation",
     "All personal data, logs, backups, traces and LLM processing in India ({{ADR-228}}); no foreign processor receives "
     "patient data. A sub-processor register lists each processor, the data it sees, its region and its contract, with "
     "Supabase EU platform logs recorded as a residency risk. Each feature has a data inventory with purposes and fields; "
     "only what the feature needs is collected.",
     "P, D", "Process, app", "Data-flow review per epic (section 11); quarterly register review.", ["E02", "P1"]),
    ("CTL-43", "data", "Retention and erasure engine",
     "Retention classes per table (LLD section 5) with tenant overrides; logs and personal data kept at least one year "
     "(DPDP Rules 6(1)(e) and 8(3)). Erasure cascades to rows, S3 objects, vectors, LangGraph checkpoints, Langfuse "
     "traces (our own job, because server-side retention needs the Langfuse Enterprise licence), caches, and backups as "
     "they age out; an erasure certificate per request; legal holds; retention runs with a dry run first "
     "({{E02-S05}}, {{E02-S06}}, {{E02-S07}}). Target: complete within 30 days of approval (Proposed, {{NFR-PRIV-5}}).",
     "C, P", "App, DB", "Erasure E2E test asserting absence in each store; restore drill confirms backups age out.",
     ["E02", "P6"]),
    ("CTL-44", "data", "Consent ledger, notices and children",
     "Per-tenant notice versions meeting DPDP Rule 3 (itemised data, purposes, withdrawal link, rights link, how to "
     "complain to the Board); an append-only ledger of notice version, purpose, language, channel and time; withdrawal "
     "in the same channel in one step; legitimate-use flags for emergencies (Act s.7(f) and (g)) so care is never "
     "blocked; for under-18s, marketing, profiling and non-clinical messages are off unless verifiable parental consent "
     "is recorded (Rule 10); disclosure of AI use and recording.",
     "P", "App", "E02 acceptance tests; counsel review of notices.", ["E02", "E06"]),
    ("CTL-45", "data", "Prohibited-data guard",
     "Aadhaar numbers are never stored. Presidio's <code>IN_AADHAAR</code> recogniser (pattern, context and checksum; off "
     "by default, so enabled explicitly (" +
     a("https://presidio.dataprivacystack.org/supported_entities/", "Presidio") + ")) runs on every inbound message, form "
     "field, OCR text and transcript; a 12-digit number passing the Verhoeff check is rejected or redacted before storage "
     "and logging with the message 'We do not store Aadhaar numbers' ({{E07-S03}}, {{E08-S11}}); policy-card text "
     "recognition never extracts it ({{E20-S03}}); checkpoints and traces keep only the placeholder ({{P6-S03}}, "
     "{{NFR-PRIV-7}}). Card data never reaches our systems (gateway-hosted checkout, LLD decision FE-02). No "
     "biometrics, including voice biometrics.",
     "P, D", "App", "Unit tests with valid and invalid samples; staging database and log scans.", ["E02", "E08"]),
    # 5.7 AI and agents
    ("CTL-46", "ai", "Presidio redaction before every LLM call and trace",
     "Redaction runs before every Vertex call and before export to Langfuse: India recognisers enabled; custom recognisers "
     "for ABHA number and address, UHID, MRN and Indian phone formats (Presidio has no ABHA recogniser); placeholders "
     "stay consistent within a turn, and tools resolve real values server-side from the session, never from model "
     "output; if the analyzer errors or takes longer than 300 ms (Proposed), no LLM call is made and the patient gets the "
     "fallback reply ({{P6-S03}}). Quality bar: recall at least 0.95 and precision at least 0.90 per entity type on 500+ "
     "Indian messages, enforced in CI ({{NFR-PRIV-6}}). Tenants add identifier patterns such as UHID formats through the "
     "privacy shield ({{E02-S11}}). Phase 1 already sends no patient identity to the model "
     "(<code>docs/security/threat-model.md:46</code>).",
     "P", "App", "Redaction corpus in English, Hindi and regional formats; leakage metric in evals.", ["P6", "E10"]),
    ("CTL-47", "ai", "Deterministic guard nodes around every LLM call",
     "Before: emergency filter (Phase 1 <code>clinic/agent/guardrails.py:26-29</code>, phrases per tenant and language), "
     "length and rate checks, prohibited-data guard. After: grounding check extended from clock times and rupee amounts "
     "(<code>clinic/agent/grounding.py:70-76</code>) to doctor names, dates, departments, UPI IDs and links; "
     "structured-output schema validation; refusal of diagnosis and dosage. An optional classifier may add an emergency "
     "flag but never remove one.",
     "P, D", "App", "Unit tests; 38-scenario suite plus the red-team suite (section 13).", ["E10", "P6"]),
    ("CTL-48", "ai", "Tool allowlists and code-injected identity",
     "Each subgraph has a fixed tool list, filtered again by tenant entitlements. Tenant, person and staff identity come "
     "from the tool context built by code (Phase 1 <code>clinic/agent/tools.py:43-49</code>) and from graph-state fields "
     "only code may set. Tool arguments are schema-validated; read tools return the minimum fields; no tool runs code, "
     "templates or arbitrary URLs. Prices, slots and fees come only from SQL tools ({{ADR-215}}).",
     "P", "App", "Injection evals PI-01 to PI-04 and the red-team suite; tool-contract unit tests.", ["E10", "P6"]),
    ("CTL-49", "ai", "Human approval and the Confirm gate",
     "Agent writes are staged and run only after the patient taps Confirm on a code-rendered summary (Phase 1 single-use "
     "tokens with a 10-minute lifetime, <code>clinic/agent/pending.py:15</code>) or after a named staff member approves at "
     "a LangGraph interrupt. AI drafts (prescriptions, discharge text, summaries, complaint tags, doctor bios, policy-card "
     "fields, duplicate merges) are labelled AI-generated and need named approval; the approval screen shows sources and "
     "changes.",
     "P", "App", "Flow tests; audit shows the approver for every AI-originated write.",
     ["E10", "E07", "E15", "E17", "E20", "E12", "E09"]),
    ("CTL-50", "ai", "Token, time and cost budgets; kill switch",
     "Per turn: at most 5 tool calls (<code>clinic/agent/loop.py:59</code>), 8 s per model call and 25 s per turn "
     "(<code>docs/security/threat-model.md:37</code>). Per conversation and per tenant per day: token budgets and AI rate "
     "limits (60 calls per minute per tenant, Proposed; over the limit, turns wait up to 10 s, then get the menu). A "
     "per-tenant kill switch, usable by the chain admin or by an operator during an incident, stops model calls within "
     "60 s and drops to menus and human handoff ({{P6-S08}}, {{NFR-AI-4}}). Circuit breaker on Vertex; never a silent "
     "failover to an endpoint outside India.",
     "P, C", "App", "Budget tests; kill-switch drill.", ["P6"]),
    ("CTL-51", "ai", "Prompt and model governance with evaluation gates",
     "Prompts versioned in the repository with per-tenant rollout; model versions pinned; a CI evaluation gate (the "
     "38-scenario suite, the red-team suite in section 13 and faithfulness checks) blocks prompt, model and tool changes. System "
     "prompts hold no personal data (Phase 1 test, <code>docs/security/threat-model.md:46</code>) and no secrets, and are "
     "treated as readable by users.",
     "P, D", "Process, CI", "Gate results stored per release.", ["P6"]),
    ("CTL-52", "ai", "Knowledge ingestion governance",
     "Only approved, current document versions are indexed (E21 document control); ingestion strips hidden text, scripts "
     "and metadata and records document code, version, approver and embedding model and version; chunks carry "
     "<code>tenant_id</code> and audience (patient or staff) under RLS; retrieved text is passed as quoted data. Gemini "
     "embeddings only for documents without personal data; sensitive text uses an India-processed or self-hosted model.",
     "P, D", "App", "Ingestion tests with poisoned documents; retrieval-scope tests.", ["E21", "E10", "P6"]),
    ("CTL-53", "ai", "Vertex AI residency and retention settings",
     "<code>asia-south1</code> regional endpoint only, 3.5-series models; single-zone provisioned throughput for tenants "
     "that need guaranteed in-India processing (" +
     a("https://docs.cloud.google.com/gemini/platform/resources/supported-capabilities", "Google") + "); "
     "<code>cacheConfig</code> <code>disableCache: true</code> on each project; request-response logging off; "
     "<code>store=false</code>; no Grounding with Google Search on patient flows, because its logs are kept for 3 days and "
     "cannot be turned off (" + a("https://docs.cloud.google.com/gemini/platform/resources/zero-data-retention", "Google") +
     "); a Google Cloud Master Agreement for the abuse-monitoring exemption (" +
     a("https://docs.cloud.google.com/gemini/platform/models/safety/abuse-monitoring", "Google") + "); no code-execution "
     "tool ({{ADR-213}}).",
     "P", "Infra, process", "Daily job reads <code>cacheConfig</code> and endpoint settings and alerts on drift.", ["P6"]),
    ("CTL-54", "ai", "Langfuse hardening and client-side masking",
     "Self-hosted in AWS Mumbai on a private network with SSO enforced; client-side masking through "
     "<code>mask_otel_spans</code> calling Presidio (" +
     a("https://langfuse.com/docs/observability/features/masking", "Langfuse") + "); our own retention and erasure jobs on "
     "ClickHouse and S3, because retention policies, server-side masking and audit logs need the Enterprise licence (" +
     a("https://langfuse.com/self-hosting/license-key", "Langfuse") + "); Terraform defaults corrected; tenant ID on every "
     "trace; access limited to named AI engineers ({{ADR-216}}).",
     "P, D", "Infra, app", "Trace scan for personal data; erasure test.", ["P6"]),
    # 5.8 Files and documents
    ("CTL-55", "files", "Upload pipeline with malware scanning and isolated parsing",
     "Type allowlist by content (magic bytes) and size limits per use (10 MB for patient and import uploads, 25 MB for "
     "controlled documents, smaller for logos and photos; {{E05-S02}}, {{E08-S05}}, {{E20-S03}}, {{E21-S01}}); files "
     "with macros refused on import; SVGs sanitised and images re-encoded without metadata; user filename discarded; "
     "uploads land in a quarantine prefix; "
     "GuardDuty Malware Protection for S3 scans each object (same-Region buckets, objects up to 100 GB, usable without full GuardDuty (" +
     a("https://docs.aws.amazon.com/guardduty/latest/ug/gdu-malware-protection-s3.html", "AWS") + ")); release only on a "
     "clean result. Parsing and OCR run in a worker with no internet egress and read access to the quarantine prefix only. "
     "Staff downloads are served as attachments with <code>nosniff</code>.",
     "P, D", "App, infra", "EICAR test file blocked; parser-isolation test.", ["E15", "E20", "E21"]),
    ("CTL-56", "files", "Document access by authorization and OTP",
     "S3 keys generated on the server; Block Public Access. Patient links point to our page, never to S3; the page needs "
     "the policy OTP ([[CTL-13]]) to the patient's own verified number before the server checks authorization and "
     "issues a presigned URL for that one object, valid for 5 minutes (Proposed) and served with "
     "<code>Cache-Control: no-store</code> ({{P8-S05}}); a successful document OTP gives a 10-minute access grant for that "
     "one document only (LLD frontend), within which each view gets a fresh 5-minute URL; prescription links expire after "
     "7 days ({{E15-S04}}); radiology "
     "images only as a view-only PACS link valid 24 hours ({{E15-S06}}). A delegate opens a report with their own OTP "
     "and only within the patient's approved delegation ({{E15-S08}}). Hold-list and critical results are never "
     "released automatically ({{E15-S07}}). Staff downloads authorized per object; every view or download audited.",
     "P, D", "App, infra", "S3 cases in the isolation suite (section 13); OTP-bypass tests.", ["E15", "P8"]),
    # 5.9 Logging, audit and detection
    ("CTL-57", "log", "Tamper-evident audit log",
     "Every business write and security event is audited with actor, tenant, action, entity, before and after hash, "
     "request ID, IP and user agent. Append-only (Phase 1 trigger <code>0001_baseline.py:348-349</code> and "
     "<code>REVOKE UPDATE, DELETE</code> at <code>:369</code>; path <code>apps/backend/migrations/versions/</code>). "
     "Per-tenant hash chain, verified daily, with a daily anchor (00:30 IST, Proposed, {{E02-S09}}) in S3 Object Lock "
     "compliance mode, where no user, including root, can delete a locked version early (" +
     a("https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html", "AWS") + "). Platform-operator access is "
     "written to the tenant's own audit and shown in its console ({{ADR-225}}).",
     "D, P", "App, DB, infra", "Daily chain-verification job; tamper test.", ["E02", "P5", "P7"]),
    ("CTL-58", "log", "Security logging, retention and time",
     "OpenTelemetry to the ADOT collector to CloudWatch Logs in ap-south-1 ({{ADR-223}}); structured records with tenant "
     "ID, request ID, actor and event type; sensitive keys redacted (Phase 1 <code>clinic/observability.py:23-36,78-81</code>), "
     "extended so phone numbers are masked to the last 4 digits and OTPs, tokens, Aadhaar-like numbers and message text "
     "become <code>[REDACTED:&lt;type&gt;]</code>, proven on a 200+ case corpus ({{P5-S02}}, {{NFR-PRIV-8}}); "
     "paths are logged without query strings (<code>clinic/api/app.py:162-169</code>). Retention of at least 365 days "
     "(CloudWatch accepts fixed values including 365 and 400 (" +
     a("https://docs.aws.amazon.com/AmazonCloudWatchLogs/latest/APIReference/API_PutRetentionPolicy.html", "AWS") + ")), "
     "which covers CERT-In's 180 days and DPDP's one year ({{NFR-PRIV-2}}; the HLD proposes 400 days); security and audit "
     "logs are also archived daily to S3 Object Lock in compliance mode for 365 days with a hash manifest ({{P5-S07}}). Clocks "
     "from the cloud time service, in UTC with the time zone recorded (CERT-In FAQ Q40, Q42). No personal data in log "
     "group names or tags.",
     "D", "App, infra", "Log-scan test in CI and staging; retention configuration check.", ["P5"]),
    ("CTL-59", "log", "Detection and alerting",
     "Organization CloudTrail to the log-archive account; GuardDuty in every account and both Regions; Security Hub with "
     "the CIS AWS Foundations Benchmark (version !!NV!!). Application detections: login-failure and MFA-reset spikes, "
     "cross-tenant denials (403/404 bursts on foreign IDs), webhook signature failures, OTP send spikes, bulk exports, "
     "access to records flagged VIP, refund anomalies, break-glass use. Routed to on-call.",
     "D", "Infra, app", "Detection tests with synthetic events; monthly alert drill.", ["P5", "P7"]),
    ("CTL-60", "log", "Cost and abuse anomaly monitoring",
     "Per-tenant metering from append-only usage events with alerts on AI tokens, messages, OTP sends and voice minutes "
     "against each tenant's baseline; AWS cost alerts (service choice !!NV!!); hard caps from [[CTL-03]].",
     "D, C", "App, infra", "Synthetic spike test.", ["E05", "P6"]),
    # 5.10 Supply chain and delivery
    ("CTL-61", "sdlc", "Security scanners in CI",
     "SAST, SCA, secret scanning, container scanning, IaC scanning and DAST against staging, with the gates in section 11. "
     "The SAST, SCA, secret, container and IaC tools were approved on 15 Dec 2026 (section 11.5); the DAST tool is Proposed. "
     "Phase 1 already runs SCA: <code>pip-audit</code> and <code>npm audit --omit=dev --audit-level=high</code> "
     "(<code>.github/workflows/ci.yml:67-68,95-96,128-129</code>).",
     "P, D", "CI", "Pipeline evidence per build.", ["P7"]),
    ("CTL-62", "sdlc", "SBOM, signed images and deploy by digest",
     "An SBOM per image; images signed in CI and the signature verified before deploy; ECR tag immutability and deploy "
     "by digest; base images pinned and rebuilt weekly. Tool choice Proposed (section 11).",
     "P, D", "CI, infra", "Staging test: an unsigned image is refused.", ["P1", "P7"]),
    ("CTL-63", "sdlc", "Dependency and action pinning",
     "Locked installs (<code>uv sync --locked</code> and <code>npm ci</code>, <code>.github/workflows/ci.yml:56,84</code>); "
     "GitHub Actions pinned by commit SHA (<code>ci.yml:48-49,77-78</code>); internal package names served only from our "
     "registry with no public fallback; each new dependency approved after a maintenance and vulnerability check; "
     "automated update PRs wait a short cooling-off period (Proposed).",
     "P", "CI, process", "Dependency review on every PR.", ["P7"]),
    ("CTL-64", "sdlc", "CI/CD identity and protected deployments",
     "GitHub Actions reach AWS through OIDC roles scoped to repository, branch and environment; no long-lived AWS keys; "
     "workflow default <code>permissions: contents: read</code> (<code>ci.yml:8-9</code>); production deploys run in a "
     "protected environment with required reviewers; pull requests from forks get no secrets; Terraform plans are "
     "reviewed before apply; Alembic migrations run as a gated pre-deploy job ({{ADR-224}}).",
     "P", "CI, infra", "IAM policy tests; a deploy attempt from an unprotected branch fails.", ["P1"]),
    ("CTL-65", "sdlc", "Review gates and threat-model upkeep",
     "CODEOWNERS requires two reviewers, one of them a security reviewer, for <code>identity</code>, "
     "<code>payments</code>, <code>compliance</code>, <code>shared</code> (tenant context, crypto), migrations that touch "
     "RLS or grants, agent tools and guards, and IaC. Every epic updates this document (new TH and CTL rows) as part of "
     "its Definition of Ready. The schema lint and the route-policy test are required checks.",
     "P", "Process", "Branch-protection export; review records.", ["P7"]),
    # 5.11 Operations, resilience and people
    ("CTL-66", "ops", "Least-privilege IAM and account separation",
     "Seven AWS Organizations accounts: management, security, log archive, shared services, dev, staging and prod "
     "({{P1-S01}}, HLD 5.1). "
     "Service control policies deny Regions other than ap-south-1 and ap-south-2, deny disabling CloudTrail, GuardDuty "
     "and Config, and deny IAM users with access keys. Per-process ECS task roles with resource-level permissions (S3 "
     "prefix, queue, key, secret); IAM Access Analyzer; human access only through IAM Identity Center with MFA; no "
     "standing human access to prod and nobody signs in with application database credentials (HLD 7.4).",
     "P, D", "Infra", "IaC policy tests; Access Analyzer has no open findings.", ["P1"]),
    ("CTL-67", "ops", "Break-glass with tenant-visible audit",
     "Two paths, both logged and reviewed. (1) Infrastructure and database: IAM Identity Center permission sets elevated "
     "just in time with a second approver, expiring after 2 hours (Proposed). (2) Application: a platform operator may "
     "open a tenant without a second approver only during a declared Sev 1 incident; this pages security on-call and "
     "notifies the tenant's DPO (HLD 7.4). The backlog has no story for this path yet ({{P3-S08}} always needs a "
     "second operator), so it needs a decision (section 14). Either path writes an entry to each affected tenant's audit, shown in its "
     "console, and gets a review within 2 business days (Proposed). Session-recording mechanism !!NV!!.",
     "P, D, C", "Process, infra", "Quarterly break-glass drill.", ["P3", "P7"]),
    ("CTL-68", "ops", "Backup, restore and disaster recovery",
     "Supabase PITR, which HIPAA projects must enable and which stops daily backups (" +
     a("https://supabase.com/docs/guides/platform/backups", "Supabase") + "); our own encrypted logical backups to S3 in "
     "ap-south-1, copied to ap-south-2 through AWS Backup (cross-Region copy and logically air-gapped vaults exist in "
     "both Regions (" + a("https://docs.aws.amazon.com/aws-backup/latest/devguide/backup-feature-availability.html", "AWS")
     + ")); S3 versioning and replication to Hyderabad. The restore runbook covers what a dump does not carry (Vault root "
     "key, settings). Quarterly restore drill with measured RPO and RTO.",
     "C", "Infra, process", "Restore drills (section 13).", ["P1"]),
    ("CTL-69", "ops", "Incident response",
     "Runbooks, severity levels, 24x7 on-call, a CERT-In point of contact, evidence preservation and support for the "
     "three notification clocks (section 12); tabletop exercises twice a year.",
     "C", "Process", "Tabletop exercises; post-incident reviews.", ["P7", "P5"]),
    ("CTL-70", "ops", "Vulnerability management and external testing",
     "Fix deadlines by severity (section 11); VAPT by a CERT-In-empanelled auditor before go-live and yearly; ABDM WASA before "
     "ABDM production; penetration test after each major release; a disclosure address for researchers.",
     "D, C", "Process", "Findings tracked to closure against the deadlines.", ["P7"]),
    ("CTL-71", "ops", "Secure configuration baselines",
     "CIS AWS Foundations Benchmark through Security Hub. Supabase: SSL enforcement, network restrictions, PITR, "
     "<code>log_connections</code> and MFA on every account, as HIPAA projects require (" +
     a("https://supabase.com/docs/guides/platform/hipaa-projects", "Supabase") + "); Data API off; replicas pinned to "
     "ap-south-1. Cognito, Vertex, Langfuse, LiveKit and Open Integration Engine baselines kept as code; drift detected "
     "daily.",
     "P, D", "Infra", "Configuration check jobs; Security Hub results.", ["P1", "P7"]),
    ("CTL-72", "ops", "Vendor and sub-processor management",
     "A data processing agreement with each hospital: processor terms (DPDP Rule 6(1)(f)), breach support, erasure on "
     "instruction (Act s.8(7)(b)), one-year log retention. Sub-processor register shared with tenants. Contracts with "
     "Supabase (HIPAA add-on and BAA), Google (Master Agreement), AWS, Meta, payment gateways and telcos. Yearly review; "
     "residency check before adding any processor.",
     "P", "Process", "Register review; contract checklist.", ["E02", "E05"]),
    ("CTL-73", "ops", "Personnel security and training",
     "Background checks for anyone with production access; NDAs; security and privacy training at joining and yearly; "
     "managed, encrypted laptops for operators and implementation engineers with no patient data stored on them; "
     "training material for hospital call-centre staff on social engineering. Access to production, AWS or the operator "
     "pool is granted only on evidence of a signed confidentiality agreement, a completed background check and "
     "training; leavers and role changes lose operator, AWS, source-code and secrets access within 24 hours (Proposed); "
     "a periodic access review records keep-or-remove decisions and completes removals within 5 working days (Proposed) "
     "({{P7-S11}}).",
     "P, C", "Process", "Training, device and access-review records.", ["P7"]),
    # Added after controls.json was first published (ids are append-only).
    ("CTL-74", "ext", "Video consultation access",
     "A join link opens our page, never the room directly; the page shows a countdown until the window opens, then needs "
     "the policy OTP ([[CTL-13]]) and recorded consent before the backend issues a join token for that one room and "
     "participant ({{P8-S06}}, {{E16-S03}}, {{E16-S04}}). Token format and lifetime follow LiveKit's access-token model "
     "(details !!NV!!; lifetime Proposed: until the slot ends). Rooms are named with random IDs, carry the tenant ID, "
     "and run on LiveKit in Mumbai. No recording or egress by default; recording starts only after the patient taps "
     "Agree, goes to the tenant's S3 prefix with SSE-KMS and is audited ({{E16-S06}}).",
     "P, D", "App, infra", "E16 acceptance tests; a forwarded link without the OTP cannot join; a token for room A "
     "fails in room B.", ["E16", "P8"]),
    ("CTL-75", "authz", "Tenant domains, embeds and patient-session binding",
     "The patient app resolves the tenant only from a verified host in <code>platform.tenant_domains</code>; an unknown, "
     "unverified or suspended host gets a generic SlotSense AI page with no tenant data ({{P8-S02}}). Patient cookies "
     "are host-only, <code>HttpOnly</code>, <code>Secure</code> and <code>SameSite=Lax</code>, and sessions are bound "
     "to one tenant, so a session from tenant A's domain is refused on tenant B's. The booking widget loads in an iframe "
     "from the tenant's patient domain; <code>frame-ancestors</code> lists only the tenant's registered origins and the "
     "widget key is bound to them; the widget sets no cookie on the hospital's domain and loads no third-party tracker "
     "({{P8-S04}}, {{E03-S07}}). Web chat calls from the widget carry a short-lived <code>X-Chat-Token</code> header "
     "instead of a cookie (random 256 bits, stored as a hash, 2 hours, bound to the tenant, the chat and the registered "
     "embedding origin, held only in the page's memory, never in storage or a URL; LLD BE-24, FE-06); the token never "
     "unlocks personal records, which still need the OTP session. Custom domains are verified by DNS before a "
     "certificate is issued.",
     "P, D", "App, edge", "Cross-domain cookie test; widget embedded on an unregistered origin refuses to load and logs "
     "the attempt; unknown-host test.", ["P8", "E03"]),
]
