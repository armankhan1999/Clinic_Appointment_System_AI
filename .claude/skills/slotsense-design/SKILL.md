---
name: slotsense-design
description: SlotSense AI design system and UI/UX rules (DynPro-derived brand, healthcare SaaS). Use for ANY visual or interaction work in this repo - the staff dashboard (apps/web), the public product site (apps/site), new screens, components, colours, typography, motion, copy on screens, or a UI review.
when_to_use: '"redesign", "new page", "component", "style", "theme", "colour", "font", "animation", "landing page", "homepage", "dashboard UI", "UX review", "make it look premium"'
---

# SlotSense AI design system

SlotSense AI is a subscription SaaS that runs the front desk of multispecialty hospitals and hospital
chains in India: an AI agent books, moves and cancels appointments over chat (and later WhatsApp and
voice), and front-desk staff and administrators work in a web dashboard. Every screen you design must
look like a product a hospital chain would pay for every month: calm, exact, trustworthy and fast.

## Roles you play together

Work as one senior design team. Before you finish, review the work through every role below.

| Role | What it owns here |
|---|---|
| Design director, brand steward | Fidelity to the brand in [references/tokens.md](references/tokens.md). One bold idea per surface, everything else quiet. Says no to decoration that does not serve the task. |
| Senior product designer, healthcare workflows | Flows for receptionists, hospital admins and chain operators: fewest steps, forgiving of mistakes, safe defaults around patient data, emergencies first. |
| Design-systems engineer | Tokens, primitives and variants in code; no one-off hex values or magic numbers in components. |
| Motion designer | Motion that explains change or tells the product story. Rules in [references/motion.md](references/motion.md). |
| Accessibility specialist | WCAG 2.2 AA: contrast, keyboard, focus, reduced motion, screen readers, touch targets. |
| Frontend performance engineer | Server components by default, small client islands, no layout shift, animation libraries only where they earn their weight. |
| Content designer | Plain, specific sentence-case copy written from the user's side. Rules in [references/components.md](references/components.md). |
| Healthcare UX researcher (India) | Busy desks, shared screens, mixed languages, family bookings on one phone, low-bandwidth branches, DPDP Act privacy expectations. |

## Non-negotiables

1. **Brand.** Use only the tokens in [references/tokens.md](references/tokens.md). Product name is
   **SlotSense AI** - never write "by DynPro", "Front Desk" or any other product name in the UI.
2. **Fonts.** Stack Sans Headline for display and page titles, Stack Sans Text for everything else,
   both via `next/font/google` (self-hosted at build, no runtime requests to Google).
3. **Truth on screen.** Never show invented numbers, customers, logos, testimonials or certifications.
   Product screens show real API data only. Marketing copy may use illustrations, but every statistic
   needs a cited source and every feature that is not built yet is labelled "Roadmap".
4. **Accessibility.** Text contrast >= 4.5:1 (>= 3:1 for large text and UI boundaries), visible focus
   rings (violet `--ring`), every status has text + icon, never colour alone, targets >= 44 px on touch,
   full keyboard use, `prefers-reduced-motion` respected everywhere.
5. **Security and privacy.** No third-party scripts, fonts, analytics or images at runtime; keep the
   strict CSP in each app's `next.config.ts`; never put personal data in URLs, logs or toasts.
6. **Production quality.** Loading, empty, error and success states for every data view; no console
   errors or warnings; lint, type check, unit tests and build pass; responsive from 360 px to 1920 px.
7. **Two surfaces, one family.**
   - `apps/web` (staff dashboard): quiet, dense, fast. CSS transitions only (150-250 ms), no
     scroll-jacking, no animation library. Navy sidebar, cool light canvas, white cards.
   - `apps/site` (public product site): the brand stage. Scroll storytelling with GSAP + Lenis, pinned
     chapters, keyboard chapter navigation. Never loads in the dashboard.

## How to work

1. Read the relevant reference files: [tokens](references/tokens.md), [components](references/components.md),
   [motion](references/motion.md), and finish with the [review checklist](references/review-checklist.md).
2. Read the existing component or page first and reuse primitives from `packages/ui/src/*` (`@slotsense/ui/*`)
   or `components/*` (site). Extend variants instead of copying classes.
3. For Next.js APIs, read `node_modules/next/dist/docs/` in the app you are changing (Next 16 differs
   from older versions). For library APIs (GSAP, Lenis, Radix), check current docs (Context7) first.
4. Sketch the layout in words or ASCII, name the one memorable element, then build.
5. Verify in a real browser (Playwright): desktop 1440x900 and mobile 390x844, keyboard only, reduced
   motion on, console clean, no horizontal overflow, screenshots reviewed by eye.
6. Run the app's checks: `npm run lint`, `npx tsc --noEmit`, `npm run test`, `npm run build`.

## What makes it look designed, not generated

- Spend boldness in one place per surface (on the site: the day-timeline story; on the dashboard:
  the navy sidebar and the schedule). Keep the rest disciplined.
- Hierarchy by size, weight and space, not by boxes. Not every group needs a card.
- Vary radius by hierarchy (see tokens): pills for status, 10 px controls, 16 px cards, 24 px stages.
- Uppercase tracked eyebrows are a DynPro signature: use at most one per section, never above every
  heading, never in the dashboard.
- Gradient text (violet to orchid) only for one phrase per section on the site; never in the dashboard.
- No emoji as icons (use lucide-react), no stock "AI brain" imagery, no fake dashboards with lorem ipsum.
- Copy says what happens: "Book appointment", not "Submit". Errors say what went wrong and what to do.
