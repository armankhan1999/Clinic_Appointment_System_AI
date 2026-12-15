# SlotSense AI product site (`apps/site`)

Public homepage for SlotSense AI. One page tells a hospital day from 07:00 to 21:00; each chapter shows
one part of the product and says whether it is **Live** today or on the **Roadmap**.

- Next.js 16 (App Router, fully static), React 19, Tailwind CSS 4.
- Motion: GSAP 3 (ScrollTrigger, SplitText) through `@gsap/react` `useGSAP`, and Lenis smooth scrolling.
  All motion lives in `components/story-motion.tsx` and only adds "from" states under
  `prefers-reduced-motion: no-preference`; the server HTML is the final state, so the page is complete
  with JavaScript off or reduced motion on.
- Design rules, tokens and the motion spec: `.claude/skills/slotsense-design/` (repo root).

## Configuration

Copy `.env.example` to `.env.local`:

| Variable | Purpose |
|---|---|
| `NEXT_PUBLIC_APP_URL` | Base URL of the staff dashboard (`apps/web`). "Staff sign in" links to `<url>/login`. Must be http(s). |
| `NEXT_PUBLIC_CONTACT_EMAIL` | Address that receives "Book a demo" emails. |

Both are inlined at build time and validated in `lib/env.ts` when `next.config.ts` loads, so a missing or
malformed value fails `next build` instead of shipping a broken link.

## Run and check (PowerShell)

```powershell
npm ci                               # in the repository root: one install for every app and package
Set-Location apps/site
Copy-Item .env.example .env.local   # then edit the two values
npm run dev                          # http://localhost:3200
npm run lint
npx tsc --noEmit
npm run test                         # unit and component tests (Vitest)
npm run build
npm run test:e2e                     # Playwright against `next start` on port 3200 (run after build)
```

## Keyboard

`J` and `K` move to the next and previous chapter (no modifiers, never while typing); the day rail and the
footer list every chapter as plain links.

## Licences

GSAP is used under its Standard "no charge" licence (https://gsap.com/standard-license): commercial use is
allowed; the licence excludes no-code visual animation builders. Lenis is MIT.
