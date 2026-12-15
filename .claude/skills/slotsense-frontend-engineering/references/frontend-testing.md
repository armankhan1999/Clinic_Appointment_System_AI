# Frontend tests

Cross-cutting testing rules (pyramid, isolation suites, evidence) are in `slotsense-testing`; this file
covers the Next.js apps.

## Commands (per app, from `CLAUDE.md` and `.github/workflows/ci.yml`)

```
npm run lint
npx tsc --noEmit
npm run test        # vitest run
npm run build
npm run test:e2e    # playwright test (needs the running stack)
```

## Unit and component tests (Vitest)

- Config `apps/web/vitest.config.mts`: `jsdom`, files `tests/unit/**/*.test.{ts,tsx}`, setup
  `tests/unit/setup.ts`, `restoreMocks` and `unstubGlobals` on.
- Testing Library (`@testing-library/react` 16.3.3) with the shared render helper `tests/unit/render.tsx`.
- Test: schema parsing (valid and drifted payloads), form validation and server field mapping, error
  mapping including outcome-unknown, query invalidation after mutations, state transitions (loading,
  empty, error, success), money and date formatting, i18n plurals.
- Mock the network at the `fetch` boundary only, with payloads copied from the real API; never mock the
  module under test, never weaken an assertion to make it pass.

## End-to-end tests (Playwright)

- Config `apps/web/playwright.config.ts`: one worker, not parallel, no retries, traces and screenshots on
  failure, projects `desktop-chromium` and `tablet-chromium`, `baseURL` from `E2E_BASE_URL`.
- `tests/e2e/global-setup.ts` refuses to run without the required staff accounts and a reachable
  dashboard: "These tests are never faked: no backend means no run."
- Use the `cleanBrowser` fixture (`tests/e2e/clean-browser.ts`): fails a test on console errors or
  warnings, page errors, 5xx responses and failed requests (intended 4xx allowed).
- Start the stack with `pwsh scripts/start.ps1 -WebPort 3100` (port 3000 on the dev PC belongs to another
  program) and set `E2E_BASE_URL=http://localhost:3100`; details in `slotsense-delivery`.
- Write specs for: the happy path, invalid input, permission denial (a role without access), conflict
  (409), outcome-unknown where practical, and the empty state.
- Phase 2 additions (LLD 12.18): two seeded tenants in every run, where cross-tenant URL and id probing
  must return 404; `apps/patient` with desktop and phone projects plus a throttled phone project for the
  budgets; `apps/ops` desktop only; axe on every route with zero serious or critical findings (needs the
  approved `@axe-core/playwright` dependency); `toHaveScreenshot` of key screens in the lightest and
  darkest allowed brand colour; CSP, Permissions-Policy and cookie attributes (`HttpOnly`, `Secure`,
  `SameSite`, `__Host-` prefix) asserted per route; recorded request URLs scanned for phone-number and
  ABHA patterns; only `/embed/*` frameable and only by registered origins; an SSE event updates the screen
  within 2 seconds and a blocked stream falls back to polling with its notice; Hindi locale rendering;
  the patient OTP flow (3 wrong attempts then the 15-minute block); a keyboard-only pass of the main
  flows. Any "[api] response did not match the contract" log (`reportBadResponse` in `packages/api-client/src/client.ts`) fails the
  run. Not verified (LLD): routing two tenant hostnames to the local patient app in CI.

## Live check before hand-off

Walk the flow in a real browser (Playwright MCP or Claude in Chrome): console clean; network tab shows
the expected requests, payloads, status codes and timings; no personal data in URLs; the database shows
exactly the expected change (`slotsense-delivery` live check list).
