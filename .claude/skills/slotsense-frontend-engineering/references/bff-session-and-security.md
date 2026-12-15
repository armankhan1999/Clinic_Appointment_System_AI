# BFF, sessions, tenant resolution and CSP

## Phase 1 as built (`apps/web`)

| Piece | Where |
|---|---|
| Browser calls `/api/v1/*` on the dashboard origin | `lib/api/staff-client.ts` (`basePath`) |
| Rewrite to FastAPI on `127.0.0.1:<API_PORT>` (validated port) | `packages/config/local-api.mjs`, `next.config.ts` (`rewrites`) |
| Session cookie `clinic_session`: `httponly=True`, `samesite="lax"`, `secure` in production, `path="/"` | `apps/backend/src/clinic/api/routes_auth.py:56-64` |
| CSRF token returned by login and `GET /auth/me`, kept in memory, sent as `X-CSRF-Token` on POST/PUT/PATCH/DELETE | `client.ts` (`send`, `fetchSession`, `refreshSession`) |
| Stale CSRF (403 with reason `csrf`) refreshed once and retried | `client.ts` (`staleToken` in `execute`) |
| 401 sends the user to sign-in (except on the login call) | `client.ts` (`redirectOn401`, `execute`) |
| Background reads (30 s auto-refresh without user input in the last minute) do not extend the 60-minute idle timeout | `client.ts` (`BACKGROUND_AFTER_MS`) |
| `proxy.ts` redirects to `/login?next=...` only when no cookie exists; skips prefetches | `proxy.ts:11-31` |
| Security headers on pages (CSP, nosniff, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, COOP, Permissions-Policy); API responses keep the API's own headers | `packages/config/security-headers.mjs`, `next.config.ts` (`headers`) |

## Phase 2 sessions (ADR-206, ADR-207; LLD 12.8, 12.9 and sequence 13.6)

- **Staff (`apps/web`):** Cognito authenticates (passkey, or password plus email OTP, for local users;
  SAML or OIDC for chains with their own identity provider). The **backend** is the OIDC client
  (authorization code with PKCE, S256 only); after validating the ID token it discards Cognito's tokens
  and creates its own server-side session with the same HttpOnly cookie and HMAC-derived CSRF token as
  Phase 1 (FE-04). Revoked Cognito JWTs still pass offline verification, so no API accepts a bare Cognito
  token. Staff sessions keep 60 minutes idle and 12 hours absolute (`P3-S01-AC3`); background polls and
  SSE streams never count as activity (`api/deps.py:55-57`, D-29). Login CSRF is bound with a
  `__Host-oidc_bind` cookie (Proposed).
- **MFA** (`P3-S02-AC1`, FE-04a): a passkey, or email OTP on a device that cannot hold one; no TOTP and
  no SMS factors, because a Cognito replica Region cannot verify TOTP. One app client for local staff and
  one per chain IdP; no tenant attribute in Cognito; federated users matched by provider and subject.
- **Step-up:** high-risk actions (patient-data export, erasure approval, role or scope change, channel or
  connector binding change, refund, bulk send, ...) need an MFA younger than 5 minutes, otherwise
  `401 REAUTH_REQUIRED` and a re-authentication redirect; no second prompt inside the window; each attempt
  audited as `auth.step_up` (`P3-S09`, `E15-S02-AC2`, `E21-S02-AC1`, LLD 7.2).
- **Patients (`apps/patient`):** no Cognito accounts. WhatsApp and Telegram identity is the verified
  channel plus the two-identifier check (full name and date of birth) on every booking; on the web the
  patient proves the phone with an OTP: 6 digits, valid 5 minutes, 3 wrong attempts per code, then new
  codes blocked for 15 minutes, at most 5 codes per number per hour, stored only as a hash
  (`P8-S03-AC2`). Cookie `__Host-ss_pt` (`HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, no `Domain`, so
  bound to the exact tenant host); 30 minutes idle and 2 hours absolute (`P8-S03-AC3`; LLD 7.2 still
  says 15 minutes idle: the backlog wins); bound to tenant and account holder, acting for persons in
  `family_links`. Documents need a link token plus a fresh OTP; the grant lasts 10 minutes for that
  document; the presigned S3 URL lasts 5 minutes (LLD 12.9, Proposed). OTP events never contain the code
  and show only the last 4 digits of the phone (`P8-S03-AC4`).
- **Operators (`apps/ops`):** separate Cognito pool, MFA required, WAF IP allowlist, cookie
  `__Host-ops_session`, 15 minutes idle and 8 hours absolute (Proposed); tenant data only under an
  approved access grant of at most 2 hours, read-only by default (`P3-S08-AC2`, Proposed), visible to the
  tenant. Never shares cookies or origins with tenant apps.
- If Cognito's Region fails over, `/login` shows a recovery-mode banner (Proposed): replicas cannot create
  users, reset passwords or run TOTP, and a federated user can sign in there only after a prior primary
  sign-in.

## Tenant resolution in the browser apps

- `apps/web`: tenant comes from the session's active membership. A user with several tenants switches
  through an API call that rotates the session; the app then clears the whole TanStack Query cache
  (`queryClient.clear()`) and reloads tenant-scoped settings.
- `apps/patient`: tenant comes from the request host (white-label domain or tenant subdomain). The
  `Host` reaches the API on the same origin; the **backend** maps it to a verified `tenant_domains` row and
  answers 404 for unknown hosts. The browser never sends a tenant id the server trusts. Read
  `node_modules/next/dist/docs/app/guides/multi-tenant.md` before host-based routing in Next.js. Not
  verified (LLD): routing two tenant hostnames to the local patient app in CI.
- Never put another tenant's data in a page cache, a static generation output or a shared server cache.
  With `cacheComponents` on (`apps/web/next.config.ts`), read the caching guide in
  `node_modules/next/dist/docs/` before caching any server data, and only cache data that is public or
  keyed by tenant and user.

## CSP (LLD 12.3, Proposed)

Phase 1 uses a static CSP with `script-src 'self' 'unsafe-inline'` because Next.js inlines its RSC payload
scripts (`packages/config/security-headers.mjs`). The two options in the installed Next.js guide
(`node_modules/next/dist/docs/app/guides/content-security-policy.md`):

| Option | Trade-off |
|---|---|
| Nonces generated in `proxy.ts`, `'strict-dynamic'` | "you **must use dynamic rendering** to add nonces" (guide line 38); every page renders per request |
| Subresource Integrity (`experimental.sri`) | keeps static generation; "This feature is experimental" (guide line 460) |

LLD proposal: nonce CSP for `apps/ops` and sensitive patient routes; the static CSP for `apps/web`;
`frame-ancestors` per tenant only on `/embed/*`; camera and microphone allowed only on video and
dictation routes; the site as a static export with headers from a CloudFront response-headers policy.
Whatever is built: `object-src 'none'`, `base-uri 'self'`, `frame-ancestors 'none'` outside `/embed/*`,
`connect-src 'self'`, no third-party script origins. HSTS and `upgrade-insecure-requests` are set at the
HTTPS edge (CloudFront/ALB). Not verified (LLD): WebRTC media against `connect-src`, and Trusted Types
with Next.js 16. Weakening the CSP needs the security engineer's sign-off.

## White-label limits (LLD 12.17, Proposed)

A hospital may set a display name (plain text, at most 40 characters per language), a logo (PNG or WebP,
at most 200 KB uploaded, re-encoded, malware-scanned, served from our origin; SVG refused) and one brand
colour (refused unless white or navy text on it reaches 4.5:1 and its edge against the page 3:1). Fonts,
focus ring, status, error, emergency and destructive colours, spacing, radius, motion, step order and
legal text are not themeable. The `ui` package repeats the contrast check at render time and falls back
to SlotSense defaults. Tenant domains are activated only after CNAME verification (sequence 13.7).

## Embeddable widget (patient booking widget, P8)

If a hospital embeds our booking widget on its own site: serve it from the patient app origin in an
iframe, allow only that tenant's registered origins in `frame-ancestors`, talk to the parent page only
through `postMessage` with an origin check, and never expose session data to the parent page.

## Security rules for frontend code

- Render user and AI text as text (React escapes it). Raw HTML insertion exists only in one reviewed
  sanitiser component, and a lint rule fails any other use (`P7-S10-AC3`); the security engineer signs off
  changes to it.
- Open external links with `rel="noopener noreferrer"`.
- Downloads of documents use short-lived URLs fetched just in time after authorization (ADR-211); never
  store presigned URLs in caches or state that outlives the view.
- File uploads: check type and size in the browser for usability, but the server is the control
  (malware scan, type sniffing, size limits).
