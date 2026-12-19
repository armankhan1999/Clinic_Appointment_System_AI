"""P8 Patient web app foundation: stories S01-S04."""

from common import BE_AGENT, OPS_AGENT, UI, qa, story, t

story(
    "P8-S01",
    t("FE", "Scaffold `apps/patient` on the shared packages with a same-origin API path",
      "New `apps/patient` (Next.js 16, `output: 'standalone'`, `packages/ui`, `packages/api-client`, `packages/i18n`), `proxy.ts` "
      "resolving the public tenant context from the Host header (cached 60 s), and `/api/*` reaching the patient API on the same origin: "
      "in production the load balancer routes `/api/*` on the patient host to the patient API (frontend decision FE-01), and in "
      "local development a route handler of the app forwards `/api/*` with the visitor's Host, because a Next.js rewrite would "
      "change it (ADR-221). Done when: the browser talks only to its own origin "
      "(P8-S01-AC1).",
      8, acs=[1], deps=["P3-S08-T02", "P1-S04-T01"]),
    t("BE", "Mount the patient API family with the public tenant endpoint and a CSP report endpoint",
      "Mount `/api/patient/v1` (backend LLD 7.4) with `GET /tenant` (public branding, languages, branches, hours) and "
      "`POST /api/patient/v1/csp-reports` (not yet in the LLD) that counts violations by directive and page without storing URLs with "
      "tokens. Done when: the shell's `/api` calls reach the patient API (P8-S01-AC1) and reports are counted (P8-S01-AC2).",
      6, acs=[1, 2], deps=["P2-S01-T01"]),
    t("FE", "Send a strict nonce CSP with no third-party origins",
      "CSP from the shared builder in `packages/config` (frontend LLD 12.3): nonce and `'strict-dynamic'` on dynamic routes, `connect-src "
      "'self'`, `img-src 'self' data: blob:`, `frame-ancestors 'none'` except `/embed/*`, `report-to` the CSP report endpoint; no "
      "third-party script, font, image or analytics. Done when: the E2E suite sees no third-party request and 0 CSP reports "
      "(P8-S01-AC2).",
      4, acs=[2], deps=["T01", "T02"]),
    t("FE", "Design the mobile-first patient shell and landing page within the performance budget",
      "Header, language switch, footer with the hospital's phone, skip link, landmarks and headings, and the landing page using "
      "`packages/ui`, server-rendered with small client islands, with a shared layout budget so pages built on it, including `/book` "
      "and `/d/[token]`, keep LCP under 2.5 s at p75 and first-load JavaScript at most 160 KB gzip (D-83, frontend LLD 12.16). "
      "Done when: the shell meets the AC3 budgets and the automated part of AC5 (focus, landmarks, headings, axe) passes in CI.",
      8, acs=[3, 5], deps=["T01"], agent=UI),
    t("FE", "Switch all text between English and Hindi and keep the choice for the session",
      "`packages/i18n` catalogues for `en` and `hi` including every error message mapped from problem codes; the choice persists for the "
      "session in a cookie and the optional language path prefix (frontend LLD 12.14). Done when: P8-S01-AC4 passes.",
      4, acs=[4], deps=["T01"]),
    t("FE", "Add Lighthouse CI budgets for the patient app",
      "Lighthouse CI configuration `apps/patient/lighthouserc.json` and a CI job on the mobile profile of frontend LLD 12.16 (1.6 Mbps "
      "down, 750 kbps up, 150 ms RTT, 4x CPU slowdown) asserting LCP under 2.5 s at p75 and first-load JavaScript at most 160 KB "
      "gzip on `/book` and `/d/[token]` (Lighthouse CI is a new dev tool to approve). `/book` arrives with E06-S03 in R1 and "
      "`/d/[token]` with P8-S05 in R2, so each URL joins the job when its page exists; until then the job measures the shell. Done "
      "when: the job fails on a budget breach (P8-S01-AC3).",
      3, acs=[3], deps=["T04"]),
    t("SEC", "Review the patient shell's headers, CSP and same-origin design",
      "Verifies CTL-22 (output encoding, CSP and security headers) and CTL-75 (tenant domains and patient-session binding): no "
      "third-party origins, nonce handling, referrer policy `no-referrer`. Done when: findings closed (P8-S01-AC1, AC2).",
      3, acs=[1, 2], deps=["T03"]),
    t("DOC", "Start the patient API guide and the patient app's `.env.example`",
      "`docs/api/patient-api.md` (family, base path, host-based tenancy, session types, `GET /tenant`, CSP reports) and "
      "`apps/patient/.env.example` with every variable the app reads. Done when: the `.env.example` check passes (P8-S01-AC1).",
      1, acs=[1], deps=["T02"], agent=BE_AGENT),
    qa("Automate the patient shell acceptance tests",
       "`apps/patient/tests/e2e/shell.spec.ts` (Playwright): every request goes to the page's own origin and `/api` reaches the patient "
       "API (AC1); request log shows no third-party domain and the CSP report count is 0 (AC2); Lighthouse CI on the LLD 12.16 mobile "
       "profile asserts LCP < 2.5 s at p75 and first-load JS at most 160 KB gzip on `/book` and `/d/[token]` as each page exists (AC3); switching to Hindi changes all text including a forced error, and persists across pages (AC4); "
       "keyboard-only walk with visible focus, landmarks and headings and axe with 0 serious or critical issues in CI, plus the manual NVDA "
       "and TalkBack pass recorded for each release (AC5). Done when: all automated checks pass and the manual pass is recorded.",
       8, deps=["T05", "T06", "T07"]),
)

story(
    "P8-S02",
    t("BE", "Resolve the tenant from the Host header against verified `tenant_domains`",
      "Patient API dependency calling `platform.resolve_tenant_domain(host)` (T6 function from p001): `<slug>.care.<product-domain>` and "
      "verified custom domains resolve to their tenant; unknown, unverified or suspended-tenant hosts get a generic answer with no tenant "
      "name or data, and the request is logged. Done when: P8-S02-AC1 and AC3 pass (server side).",
      6, acs=[1, 3], deps=["P8-S01-T02", "P2-S01-T01"]),
    t("OPS", "Serve tenant domains through a CloudFront multi-tenant distribution with managed certificates",
      "In the `edge` module: the patient multi-tenant distribution with a wildcard certificate for `*.care.<product-domain>`, origin "
      "request policy forwarding Host, ALB `preserve_host_header` on, and an IAM role letting the backend create distribution tenants and "
      "certificates for custom domains. CloudFront limits on alternate domains and certificates are Not verified; check the quotas page "
      "before committing. Done when: a new tenant subdomain and a verified custom domain both serve the app (P8-S02-AC1, AC2).",
      8, acs=[1, 2], deps=["P1-S04-T01"]),
    t("BE", "Verify a hospital's custom domain and issue its certificate within an hour",
      "`GET`/`POST /api/v1/tenant/domains`, `POST .../{domain_id}/verify`, `DELETE ...` (backend LLD 7.3): returns the CNAME and TXT "
      "records, verifies DNS, creates the distribution tenant and certificate, moves `tenant_domains.status` through `pending_dns`, "
      "`verifying`, `active`, and reports status; target live within 1 hour (Proposed); audit `tenant_domain.changed`. Done when: "
      "P8-S02-AC2 passes.",
      8, acs=[2], deps=["T01", "T02"]),
    t("BE", "Bind patient sessions to the tenant host",
      "Patient session middleware: the `__Host-ss_pt` cookie is host-only and the session row's `tenant_id` must equal the Host's tenant, "
      "otherwise the session is ignored and the request treated as anonymous. Done when: a tenant A session presented on tenant B's domain "
      "is not accepted (P8-S02-AC4).",
      3, acs=[4], deps=["T01", "P8-S03-T02"]),
    t("FE", "Render tenant branding server-side and a neutral page for unknown hosts",
      "`apps/patient/proxy.ts` and the root layout render the tenant's name, logo (served from our origin) and colour from the public "
      "tenant context (white-label limits of frontend LLD 12.17), refreshed within 5 minutes of a branding change (cache TTL), and a "
      "generic 'SlotSense AI' page with no tenant name for unknown, unverified or suspended hosts. Branding is written by E05-S06. Done "
      "when: P8-S02-AC1, AC3 and AC5 pass.",
      4, acs=[1, 3, 5], deps=["T01"]),
    t("FE", "Design custom-domain management in the console",
      "Domain list with status, the CNAME record to create, 'Re-check' and 'Remove' (re-auth) in `/settings/branding` (frontend LLD "
      "12.5). Done when: axe passes and status changes are announced (P8-S02-AC2).",
      4, acs=[2], deps=["T03"], agent=UI),
    t("SEC", "Review host-based tenant resolution and cookie binding",
      "Verifies CTL-75 (tenant domains, embeds and patient-session binding): host header handling behind CloudFront, verification tokens, "
      "no tenant data on unknown hosts. Done when: findings closed (P8-S02-AC3, AC4).",
      3, acs=[3, 4], deps=["T04"]),
    t("DOC", "Write the custom-domain setup guide for hospitals",
      "Admin guide: DNS records to create, verification and certificate timing, removal. Done when: reviewed (P8-S02-AC2).",
      2, acs=[2], deps=["T03"], agent=BE_AGENT),
    qa("Automate the branded-domain acceptance tests",
       "`apps/patient/tests/e2e/domains.spec.ts` with two tenant hostnames mapped locally (CI routing of two hostnames is Not verified; "
       "set up with hosts entries in the runner) and backend tests: `sunrise.` plus the patient domain renders Sunrise's branding (AC1); "
       "a custom domain verifies, gets a certificate and shows its status (AC2, staging with a test domain); unknown, unverified and "
       "suspended hosts show the generic page and are logged (AC3); a tenant A cookie on tenant B's host is not accepted (AC4); a branding "
       "change shows within 5 minutes (AC5). Done when: all pass.",
       8, deps=["T05", "T06", "T07", "T08"]),
)

story(
    "P8-S03",
    t("BE", "Send a 6-digit code by WhatsApp, falling back to SMS, with the shared OTP limits",
      "`apps/backend/src/clinic/identity/app/patient_otp.py` and `POST /api/patient/v1/otp/challenges` (backend LLD 7.4): 6-digit code "
      "valid 5 minutes, stored as a hash in `otp_challenges`, sent through `notify` (P4-S07) on the WhatsApp authentication template with "
      "SMS fallback; the same response whether or not the number is known; 3 wrong attempts invalidate the code and block new codes for "
      "15 minutes, at most 5 codes per number per hour (KNOWN-CONFLICTS item 3), with limits failing closed if Valkey is down; when both "
      "channels fail the API says so without revealing anything else. Done when: P8-S03-AC1, AC2 and AC5 pass (server side).",
      8, acs=[1, 2, 5], deps=["P4-S07-T02", "P8-S02-T01", "P2-S08-T02"]),
    t("BE", "Verify the code and create a 30-minute patient session bound to tenant and account holder",
      "`POST /api/patient/v1/otp/challenges/{challenge_id}/verify`: on success marks the code used, creates a `patient_sessions` row "
      "(30 minutes idle, 2 hours absolute) bound to the tenant and account holder (E06-S01), sets `__Host-ss_pt` (httpOnly, Secure, "
      "SameSite=Lax, host-only) and returns a CSRF token; `OTP_INVALID`, `OTP_EXPIRED`, `OTP_LOCKED` otherwise. Done when: P8-S03-AC2 "
      "and AC3 pass.",
      6, acs=[2, 3], deps=["T01", "E06-S01-T01"]),
    t("BE", "Keep codes and full phone numbers out of OTP logs and audit rows",
      "OTP events log and audit (`patient.otp_requested`, `patient.otp_verified`, `patient.otp_locked`) with the last 4 digits of the "
      "phone only and never a code value (NFR-PRIV-8). Done when: P8-S03-AC4 passes.",
      2, acs=[4], deps=["T02"]),
    t("FE", "Wire the patient sign-in flow and the both-channels-failed message",
      "`apps/patient` `/login`: phone entry, code request, verify, session state from `GET /session`, return to the sensitive page that "
      "asked for the code; when both channels fail it shows the hospital's phone number and nothing else. Done when: Playwright covers the "
      "flow (P8-S03-AC1, AC5).",
      4, acs=[1, 5], deps=["T02"]),
    t("FE", "Design the accessible code-entry screen",
      "Code input with a label, `autocomplete=\"one-time-code\"`, paste accepted, errors announced through a live region, and the "
      "lockout wait time shown. Done when: the automated part of P8-S03-AC6 (label, paste, one-time-code autofill, announced errors, "
      "axe) passes in CI.",
      4, acs=[6], deps=["T04"], agent=UI),
    t("SEC", "Review the patient OTP service",
      "Verifies CTL-13 (OTP service controls) and CTL-12 (patient identity): enumeration resistance, attempt and rate limits, hashed "
      "codes, session binding. Done when: findings closed (P8-S03-AC2, AC3, AC4).",
      3, acs=[2, 3, 4], deps=["T03"]),
    t("DOC", "Document the patient OTP endpoints and limits",
      "Add the OTP challenge and verify endpoints, the shared OTP policy, session lifetimes and `OTP_INVALID`, `OTP_EXPIRED`, `OTP_LOCKED` "
      "to `docs/api/patient-api.md`. Done when: matches the OpenAPI document (P8-S03-AC1, AC2, AC3).",
      1, acs=[1, 2, 3], deps=["T02"], agent=BE_AGENT),
    qa("Automate the patient OTP acceptance tests",
       "`apps/backend/tests/integration/test_patient_otp.py` with channel fakes and a fixed clock, plus `apps/patient/tests/e2e/otp.spec.ts`: "
       "a 6-digit code valid 5 minutes goes by WhatsApp and by SMS when WhatsApp fails (AC1); the 4th attempt after 3 wrong ones is refused, "
       "new codes blocked 15 minutes and the 6th code in an hour refused (AC2); a correct code sets the cookie with the attributes, binds "
       "tenant and account holder, expires after 30 minutes idle and cannot be reused (AC3); logs and audit rows hold no code and only the "
       "last 4 digits (AC4); both channels failing shows the hospital phone only (AC5); label, paste, autofill and announced-error checks in CI plus the manual NVDA and TalkBack pass recorded for each release (AC6). Done when: "
       "all pass.",
       8, deps=["T05", "T06"]),
)

story(
    "P8-S04",
    t("BE", "Bind the widget key to the hospital's allowed origins",
      "Widget origins as `tenant_domains` rows of kind `widget_origin` (data LLD 3.2); `/embed/*` responses set `frame-ancestors` to the "
      "tenant's registered origins (set per request in `proxy.ts` from the tenant context); a load from another origin is refused and "
      "logged. Done when: P8-S04-AC2 passes.",
      4, acs=[2], deps=["P8-S02-T01"]),
    t("BE", "Build the web-chat adapter and patient chat endpoints to the same agent graph, consent first",
      "`apps/backend/src/clinic/channels/infra/webchat.py` on the transport-neutral message model (backend LLD 10.1, 10.5) and "
      "`POST /api/patient/v1/chat/sessions`, `.../messages` (202), `.../events` (SSE) and `.../actions`: the first exchange shows the "
      "privacy notice and records consent through `Consents.record` (E02-S02-T03) before any message is published as `message.received` "
      "to the `agent-turns` queue and run by the same assistant turn runner as the other channels (E10-S01-T05). This task is the single "
      "build owner of the web-chat adapter: E03-S07 (R2) reuses it and should depend on this task. Done when: "
      "P8-S04-AC3 passes.",
      12, acs=[3], deps=["T01", "E02-S02-T03", "E10-S01-T05"]),
    t("BE", "Hand web chat to the staff inbox when staff are available, otherwise show phone and hours",
      "A 'talk to a person' request creates a `handoff_tickets` row (with the conversation and queue columns of E10-S07-T01; the inbox "
      "that serves it is E10-S07) when the tenant's handoff hours say staff are "
      "available; otherwise the chat shows the hospital's phone number and hours. Done when: P8-S04-AC4 passes.",
      4, acs=[4], deps=["T02", "E10-S07-T01"]),
    t("FE", "Build the one-line embed loader that frames the widget from the tenant's patient domain",
      "A small loader script served from the tenant's patient domain that inserts an iframe to `/embed/book` or `/embed/chat`, resizes it "
      "with `postMessage` (origin checked both ways) and sets no cookie on the hospital's domain. Done when: P8-S04-AC1 passes.",
      6, acs=[1], deps=["T01", "P8-S01-T01"]),
    t("FE", "Wire the chat client: consent step, SSE replies and fallbacks",
      "Chat client in `apps/patient`: starts a session, shows the consent step first, sends messages, renders replies and buttons from "
      "the SSE stream with reconnect, and shows the phone-and-hours fallback. Done when: Playwright covers consent then a reply "
      "(P8-S04-AC3, AC4).",
      4, acs=[3, 4], deps=["T02", "T03"]),
    t("FE", "Design the embedded booking and chat widgets for keyboard and screen-reader use",
      "`/embed/book` and `/embed/chat` (frontend LLD 12.6): open, use and close without a mouse, focus kept inside the open widget, new "
      "messages announced through a polite live region, OTP and payment steps opened in a new top-level tab. Done when: the automated part "
      "of P8-S04-AC5 (keyboard open, use and close, live-region announcements, axe) passes in CI.",
      8, acs=[5], deps=["T05"], agent=UI),
    t("SEC", "Review the embed, origin binding and web-chat data handling",
      "Verifies CTL-75 (embeds and patient-session binding), CTL-22 (frame-ancestors and CSP) and CTL-37 (patient message hygiene): no "
      "cookies on the host page, consent before processing, no personal record shown before OTP. Done when: findings closed "
      "(P8-S04-AC1, AC2, AC3).",
      3, acs=[1, 2, 3], deps=["T02", "T04"]),
    t("DOC", "Write the embed guide for hospitals and document the chat endpoints",
      "Hospital-facing guide for the one-line embed code and registering allowed website origins, and the chat endpoints in "
      "`docs/api/patient-api.md`. Done when: reviewed (P8-S04-AC1, AC2, AC3).",
      2, acs=[1, 2, 3], deps=["T04"], agent=BE_AGENT),
    qa("Automate the widget and web-chat acceptance tests",
       "`apps/patient/tests/e2e/embed.spec.ts` with a fixture hospital page on an allowed origin and one on another origin: the iframe "
       "loads from the patient domain, sizes to the page and sets no cookie on the host (AC1); the other origin is refused and logged (AC2); "
       "the consent step appears before the first message reaches the agent, using a scripted model double (AC3); 'talk to a person' "
       "creates an inbox ticket when staff are available and shows phone and hours otherwise (AC4); keyboard-only open, use and close "
       "with live-region announcements and axe clean in CI, plus the manual NVDA and TalkBack pass recorded for each release (AC5). "
       "Done when: all pass and the manual pass is recorded.",
       8, deps=["T06", "T07"]),
)
