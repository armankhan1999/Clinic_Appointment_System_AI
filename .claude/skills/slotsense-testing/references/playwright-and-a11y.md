# Playwright end to end and accessibility

## What exists (read 12 Dec 2026)

| App | Config | Projects | Notes |
|---|---|---|---|
| `apps/web` (staff dashboard) | `apps/web/playwright.config.ts` | `desktop-chromium` (Desktop Chrome device), `tablet-chromium` (820x1180) | Real stack, nothing mocked; `workers: 1`, `retries: 0`; `global-setup.ts` fails fast if the stack or test accounts are missing; env `E2E_BASE_URL`, `E2E_EXPECT_TIMEOUT_MS`, `E2E_TEST_TIMEOUT_MS`. CI does not run these specs: run them yourself against the started stack |
| `apps/site` (product site) | `apps/site/playwright.config.ts` | `desktop` (1440x900), `phone` (390x844, touch) | `webServer` runs `next start` on port 3200; `retries` 1 in CI, 0 locally; run in CI |

The `clean-browser.ts` auto fixture in `apps/web/tests/e2e` fails a test on console errors or warnings,
page errors, 5xx responses or failed requests (except `ERR_ABORTED`). Every new spec uses it.

## Gaps (Proposed changes; each needs the user's agreement)

1. `apps/web` has no 1440x900 or 390x844 project, while the design skill reviews at those sizes. Proposed:
   add `desktop-1440` and `phone-390` projects (the phone project matters for `apps/patient`, P8).
2. No automated accessibility scan exists in either app (no axe dependency in `package.json`). The backlog
   requires one: 0 serious or critical axe violations per route in CI, plus a manual NVDA and TalkBack
   pass per release (NFR-A11Y-1; UI criteria say "an axe-core scan reports zero serious or critical
   issues"). The LLD proposes `@axe-core/playwright`; its version and maintenance status are Not verified
   and it is a new dev dependency: check it, then ask the user before adding it.
3. `apps/patient` (P8) does not exist yet; give it the same clean-browser fixture, projects and axe check
   from its first spec.

## Writing specs

- One spec file per feature area; test names quote the criterion ID (`E07-S03-AC2 ...`).
- Use roles and accessible names for locators (`getByRole`, `getByLabel`); no CSS or XPath selectors
  tied to styling.
- Wait for conditions (`expect(...).toBeVisible()`, `waitForResponse`), never fixed sleeps.
- Log in through the real login (`signIn` / `signInAs` in `apps/web/tests/e2e/support.ts`), with test
  accounts from environment variables, never hard-coded credentials.
- Each spec creates the data it needs through the API, the UI or the E2E fixtures in
  `apps/backend/tests/e2e_support` (every row carries the E2E marker; `cleanup` refuses unmarked rows).
- Cover: the happy path; a validation error; a permission failure (a lower role); a cross-tenant attempt
  once tenants exist (URL with another tenant's ID shows not-found); loading, empty and error states;
  keyboard-only completion of the main task.
- Check network for the main calls: status codes, `X-Request-ID`, `Cache-Control: no-store` on API
  responses, no personal data in URLs or query strings.

## Accessibility checks (manual until the axe check exists)

From the design skill (`slotsense-design`, WCAG 2.2 AA): text contrast at least 4.5:1 (3:1 for large text
and UI boundaries); visible focus; every status has text and an icon, never colour alone; touch targets at
least 44 px (the design rule; NFR-A11Y-2's floor is 24 x 24 CSS px); works at 200% zoom and 360 px width
without horizontal scroll; patient pages load at most 500 KB on first load (NFR-A11Y-2, Proposed); reduced
motion respected. Live checks run at 1440x900 and 390x844 (backlog definition of done). Record each check in
the report as Pass, Fail or Not verified.

## Languages

Patient-facing pages and messages are tested in English and Hindi at least, and in every language a pilot
tenant enables: text fits, no clipped Devanagari, dates and amounts formatted for `en-IN` and `hi-IN`
(₹ with Indian digit grouping, times in the branch's time zone, NFR-I18N-2). A pseudo-locale run catches
hard-coded strings, and PDFs render each enabled script (NFR-I18N-1).
