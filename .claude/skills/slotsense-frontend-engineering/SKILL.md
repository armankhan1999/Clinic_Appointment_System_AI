---
name: slotsense-frontend-engineering
description: Engineering rules for the SlotSense AI Next.js apps (apps/web staff console, apps/patient, apps/ops, apps/site) - the same-origin BFF with HttpOnly session cookie and in-memory CSRF token, Cognito staff sign-in through the backend, OTP patient sessions, the typed API client with zod-validated responses, TanStack Query keys and caching, Server-Sent Events live updates, react-hook-form + zod forms with RFC 9457 error mapping, outcome-unknown writes, Idempotency-Key and ETag handling, tenant safety in the browser, strict CSP, white-label limits, i18n (en-IN, hi-IN, regional), WCAG 2.2 AA mechanics, performance budgets, and Vitest/Playwright tests against the real stack. Use for ANY frontend code, data fetching, form, client state, session, CSP or frontend test work. Visual design, layout, components' look and motion belong to slotsense-ui-designer and slotsense-design.
when_to_use: '"Next.js", "React", "page", "route", "server component", "client component", "TanStack Query", "useQuery", "mutation", "form", "zod", "react-hook-form", "BFF", "proxy.ts", "CSRF", "CSP", "i18n", "Hindi", "locale", "Playwright", "Vitest", "apps/web", "apps/patient", "apps/ops"'
---

# Frontend engineering for SlotSense AI

Four Next.js apps share one pattern (ADR-221, Proposed): the browser talks only to its own origin; `/api/*`
on that origin reaches FastAPI; the backend owns sessions, authorization and tenancy. LLD sections 12-13
(`phase 2/SlotSense-AI-Phase-2-LLD.html#s12-1` onwards) are authoritative for routes, sessions, data
flow, live updates, forms, i18n, accessibility, budgets, theming and tests.

| App | Users | Routes (LLD 12.5-12.7) | Status |
|---|---|---|---|
| `apps/web` | tenant staff console | 58 in ten groups | exists (Phase 1 staff dashboard) |
| `apps/patient` | patients, white-label per tenant domain, OTP sessions | 24, usable on a low-end phone | new (P8) |
| `apps/ops` | our operations team; separate Cognito pool; IP-restricted | 17 | new |
| `apps/site` | public product site (GSAP + Lenis), static export | 1 existing + 4 proposed | exists; mostly design work |

One npm workspace holds the apps and the shared packages `ui`, `api-client`, `schemas`, `i18n`, `config`
(Proposed FE-03; no Turborepo or Nx yet).

Split of work: **slotsense-ui-designer** owns visual design, screens, component look, motion and UX
review (`slotsense-design`). This skill owns everything that makes the screen work: data, state, session,
forms, errors, i18n mechanics, accessibility mechanics, performance and tests. Build to the designer's
spec; ask the designer when a state or layout is missing.

## Read first: this is not the Next.js you know

`apps/web/AGENTS.md`: Next.js 16 "has breaking changes"; read the guide in `node_modules/next/dist/docs/`
before writing code. Installed versions (`apps/web/package.json`): next 16.5.1, react 19.3.1,
@tanstack/react-query 5.105.3, react-hook-form 7.91.0, zod 4.6.7, @hookform/resolvers 7.0.1, radix-ui
1.8.1, tailwindcss 4.3.4, typescript 6.0.3, vitest 5.1.0, @playwright/test 1.64.1.
`apps/web/next.config.ts` enables `cacheComponents` and `partialPrefetching`; `proxy.ts` replaces middleware.

## Non-negotiables

1. **Same-origin BFF.** Browser code calls its own origin only (staff `/api/v1`, patient
   `/api/patient/v1`, ops `/api/ops/v1`; Phase 1 `apps/web/lib/api/staff-client.ts`). In development the Next.js
   rewrite forwards it (`packages/config/local-api.mjs`); in AWS, CloudFront and the ALB route `/api/*` straight
   to FastAPI (Proposed FE-01). No CORS, no backend host names in the client, no third-party runtime
   requests (no CDNs, analytics, fonts or gateway scripts from other origins; payments open the
   gateway's hosted page, FE-02).
2. **No tokens in JavaScript.** The session is an HttpOnly cookie set by the API
   (`apps/backend/src/clinic/api/routes_auth.py:56-64`); Cognito tokens never reach the browser and the
   backend keeps none (FE-04); the CSRF token lives in memory only and is sent as `X-CSRF-Token` on
   unsafe methods (`send` in `packages/api-client/src/client.ts`). Never `localStorage` or `sessionStorage` for session
   data, CSRF tokens or personal data. No Next.js Server Actions for business writes (FE-05).
3. **The server decides.** `proxy.ts` only redirects when there is no cookie (`proxy.ts:6-10`); hiding a
   button is a convenience, never authorization. Every permission is enforced by the API.
4. **Validate every response.** Use `apiRequest(path, schema)` with a zod schema
   (`requestJson`); a mismatch throws `BAD_RESPONSE` and is reported. No `any`, no unchecked casts.
5. **Four states on every screen:** loading, empty, error, success, plus outcome-unknown for writes
   (`isOutcomeUnknown`, `packages/api-client/src/errors.ts:86-92`): a timed-out booking is "we could not confirm", never
   "failed".
6. **Tenant safety in the browser.** The tenant comes from the session (staff) or the host (patient app);
   never from a query string or client state the API trusts. Query keys and any client cache are cleared
   on sign-out and on tenant switch. Details in
   [references/bff-session-and-security.md](references/bff-session-and-security.md).
7. **No personal data in URLs, logs or telemetry.** Use ids in routes, never phone numbers or names; no
   `console.log` of payloads; error reports carry the request id only.
8. **Contract changes move with the backend.** Phase 2 moves to RFC 9457 problem details and adds
   `Idempotency-Key`, ETag/If-Match and cursor pagination (ADR-222). The client parses both the Phase 1
   envelope and problem details first (`errorFromResponse`, `client.ts`), so endpoints can switch one
   at a time; the UI chooses its message by `code` from the catalogue (LLD 12.13).
9. **Accessibility and performance are acceptance criteria:** WCAG 2.2 AA with 0 serious or critical axe
   violations per route (`NFR-A11Y-1`), 360 px and 200% zoom on patient pages (`NFR-A11Y-2`), LCP p75 <
   2.5 s on a mid-range Android over 4G (`NFR-PERF-6`), and the per-app budgets in
   [references/i18n-a11y-performance.md](references/i18n-a11y-performance.md).
10. **Live updates carry ids only.** One Server-Sent Events stream per tab tells the client what changed;
    data always comes back through the validated REST API (LLD 12.12, Proposed).
11. **White-label has limits.** A tenant changes its name, logo and one brand colour; focus, status colours
    and type are not themeable and contrast is checked automatically (LLD 12.17).
12. **Tests run against the real stack.** Playwright specs need real accounts and a running backend
    (`tests/e2e/global-setup.ts`), and every spec asserts a clean browser (`tests/e2e/clean-browser.ts`).

## References

| Topic | File |
|---|---|
| BFF, session, CSRF, Cognito flow, patient OTP, tenant resolution, CSP, white-label | [references/bff-session-and-security.md](references/bff-session-and-security.md) |
| API client, TanStack Query keys, caching, live updates (SSE), server rendering | [references/data-layer.md](references/data-layer.md) |
| Forms, validation, server errors, idempotency, concurrency | [references/forms-and-errors.md](references/forms-and-errors.md) |
| i18n, accessibility mechanics, performance | [references/i18n-a11y-performance.md](references/i18n-a11y-performance.md) |
| Unit and E2E tests, live checks | [references/frontend-testing.md](references/frontend-testing.md) |

## How to build a frontend task

1. Read the story, the acceptance criteria, the LLD frontend section (route map, data flow), the
   designer's spec, and the API contract (OpenAPI or `docs/api/staff-api.md` in Phase 1).
2. Read the relevant Next.js guide in `node_modules/next/dist/docs/` for any API you have not used in this
   version.
3. Add or update the zod schemas for the endpoints, the query keys, and the endpoint functions in
   `lib/api/endpoints.ts`.
4. Write unit tests first for logic: schema parsing, form validation, error mapping, state transitions.
5. Build the feature in `features/<area>/`, routes in `app/`, shared pieces in `components/` (designer
   owns their look).
6. Run the checks: `npm run lint`, `npx tsc --noEmit`, `npm run test`, `npm run build` in each touched app
   (as `.github/workflows/ci.yml` runs them).
7. Start the stack and run the Playwright specs (`npm run test:e2e`); walk the flow in a browser at
   1440x900 and 390x844 including invalid input, permission denial, another tenant's id, slow network
   and outcome-unknown; check console and network.
8. Hand off with evidence (`slotsense-delivery`).

## Review checklist

- [ ] Same-origin calls only; no tokens or personal data in storage, URLs or logs.
- [ ] Every response validated with zod; errors mapped to catalogued messages; request id shown for support.
- [ ] Loading, empty, error, success and outcome-unknown states present and tested.
- [ ] Query keys complete; mutations invalidate exactly what they change; cache cleared on sign-out.
- [ ] Forms: client schema mirrors server limits; server 422 fields mapped; double submit prevented.
- [ ] Strings in the message catalogue; dates, numbers and money formatted for the locale and time zone.
- [ ] Keyboard, focus, labels, contrast checked; reduced motion respected.
- [ ] Lint, types, unit, build, E2E with a clean browser; no `eslint-disable`, `any` or skipped tests.
