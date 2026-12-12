# Internationalisation, accessibility and performance

LLD 12.14 (i18n), 12.15 (accessibility), 12.16 (budgets) and 12.17 (theming) are authoritative; values
there are Proposed until the pilot measures them. The backlog NFRs are the acceptance bar.

## Internationalisation (`NFR-I18N-1`, `NFR-I18N-2`, LLD 12.14)

Scope: English and Hindi in R1 (E10), the tenant's regional languages in R2 under the plan's entitlement.
Locale tags in Phase 1 code: `en-IN` (`apps/web/lib/dates.ts:7`; numbers with `Intl.NumberFormat("en-IN")`,
`features/admin/metrics/weekly-metrics.tsx:17-18`). Use `hi-IN` for Hindi formatting; Not verified (LLD):
the default numbering system Chrome on Android uses for `hi-IN`, so test digits on a device.

| Text | Owner | Stored in |
|---|---|---|
| Product UI strings | SlotSense; professional translation reviewed by a native speaker | `packages/i18n/messages/<locale>.json`, versioned with the code |
| Tenant content (approved answers, templates, journey instructions, notices, bios) | The hospital approves each language; machine translation only as a draft | `translation_strings`, `notice_versions` |
| Conversation text | Patients and staff; never rewritten | `messages` |

- Mechanism (Proposed): locale dictionaries loaded by Server Components as in the installed Next.js guide
  (`node_modules/next/dist/docs/app/guides/internationalization.md`) plus `Intl`; **no i18n library at
  first**. Adding one needs the user's approval.
- Patient app: a `[lang]` route segment; choice order path, then the `ss_lang` cookie, then the
  conversation language from a WhatsApp link, then the tenant default, then `Accept-Language`, always
  limited to the tenant's enabled languages. Staff console: English UI in R1, Hindi in R2 (Proposed),
  stored on the staff profile.
- `<html lang>` follows the locale (fixed to `en` today, `apps/web/app/layout.tsx`); mixed-language
  fragments carry their own `lang`.
- Fonts: Stack Sans Text has only latin subsets, so Hindi pages add Noto Sans Devanagari and each regional
  script its Noto family, self-hosted and loaded only on that locale's pages (`font-src 'self'`). Not
  verified (LLD): the rupee glyph (U+20B9) in Stack Sans.
- Times are stored as UTC and shown in the branch's IANA time zone; the API sends labels and the UI never
  converts zones (`lib/dates.ts:1-5`). Money arrives as integer paise and is shown as ₹ with Indian digit
  grouping (for example ₹1,50,000.00) through `Intl.NumberFormat(locale, { style: "currency",
  currency: "INR" })` (`NFR-I18N-2`).
- Rules: no string concatenation for sentences (word order differs); plurals through the catalogue;
  missing translations fall back to English and raise a metric, never a blank; the UI never
  machine-translates clinical or legal text on the fly.

## Accessibility (WCAG 2.2 AA; `NFR-A11Y-1`, `NFR-A11Y-2`; visual rules in `slotsense-design`)

- Targets: 0 serious or critical axe violations per route in CI; text contrast >= 4.5:1; full keyboard
  operation with visible focus; a manual screen-reader pass (NVDA and TalkBack) per release; patient pages
  usable at 360 px width and 200% zoom, touch targets >= 24 x 24 CSS px (`slotsense-design` asks for 44 px
  on touch: build to the stricter one).
- The axe check needs `@axe-core/playwright`, a new dev dependency that needs the user's approval (LLD
  12.18; `slotsense-testing` `references/playwright-and-a11y.md`). Until it is approved, run axe manually
  in the browser and report it as a manual check.
- Engineering mechanics: semantic elements first (`button`, `a`, `label`, `table`), Radix primitives for
  dialogs, menus and popovers (`radix-ui` 1.8.1) so focus trapping and ARIA come built in; everything
  reachable by keyboard; focus returns to the trigger when a dialog closes; async results announced with
  `role="alert"` for errors (pattern in `features/admin/doctors/leave-manager.tsx:164`) and `role="status"`
  or the toaster for success; `prefers-reduced-motion` respected; WCAG 2.2 target-size and
  focus-not-obscured rules applied to sticky headers and footers.

## Performance (`NFR-PERF-6`, LLD 12.16)

Google's "good" thresholds: LCP within 2.5 s, INP 200 ms or less, CLS 0.1 or less, at the 75th percentile
of page loads (https://web.dev/articles/vitals, fetched 12 December 2026). `NFR-PERF-6`: LCP p75 < 2.5 s
on a mid-range Android phone over 4G, and any staff action that calls the API shows its result in < 2 s at
p95. `NFR-A11Y-2`: first load <= 500 KB on patient pages.

| Budget (LLD 12.16, Proposed) | Staff console | Patient app |
|---|---|---|
| LCP field p75 | <= 2.0 s | <= 2.5 s |
| INP field p75 | <= 200 ms, including "call next" and slot selection | <= 200 ms |
| CLS field p75 | <= 0.1 | <= 0.1 |
| JavaScript first load (compressed) | <= 250 KB per route | <= 100 KB on `/book` and `/d/[token]` |
| Other | schedule board for 40 doctors in <= 100 ms; lists over 200 rows virtualised | HTML, CSS and fonts <= 150 KB first page; tenant logo <= 30 KB |

- Field data: `useReportWebVitals` posting to our own `/api/v1/rum` endpoint, sampled, with route templates
  instead of real paths (no link tokens) and no personal data; no third-party analytics.
- Keep client JavaScript small: Server Components by default, client components only where needed,
  dynamic import for heavy, rarely used widgets; reserve space for async content (skeletons sized like the
  result) to keep CLS low; keep event handlers light for INP.
- Measure with `npm run build` output and a production build in the browser (Performance panel,
  Lighthouse, a throttled phone project in Playwright); report before and after numbers when a change
  targets performance.
- OpenTelemetry for the Next.js server: read `node_modules/next/dist/docs/app/guides/open-telemetry.md`
  before instrumenting; no personal data in span attributes.
