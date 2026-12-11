# Review checklist (run before calling UI work done)

## Brand and craft
- [ ] Only tokens from tokens.md; no stray hex values in components (`grep -rn "#[0-9a-fA-F]\{6\}" components features app`).
- [ ] Product name is "SlotSense AI" only; no "by DynPro", "Front Desk" or other names.
- [ ] One memorable element per surface; nothing decorative without a job.
- [ ] Radius, spacing and type follow the scale; headings in Stack Sans Headline.
- [ ] No invented data, customers, logos, certifications; statistics cite a source; roadmap items labelled.

## Accessibility (WCAG 2.2 AA)
- [ ] Text contrast >= 4.5:1, large text and UI boundaries >= 3:1.
- [ ] Every interactive element reachable and usable by keyboard; visible focus ring; logical order.
- [ ] Landmarks (`header`, `nav`, `main`, `footer`), one `h1`, headings in order, labels on inputs.
- [ ] Status never by colour alone; icons decorative (`aria-hidden`) or labelled.
- [ ] `prefers-reduced-motion: reduce` shows every final state without movement.
- [ ] Touch targets >= 44 px; works at 200 % zoom and 360 px width without horizontal scroll.

## States and behaviour
- [ ] Loading, empty, error (with retry and request id) and success states.
- [ ] Destructive actions confirm with the object's name; focus returns to the trigger after dialogs.

## Performance and security
- [ ] Server components by default; animation libraries only in `apps/site` client islands.
- [ ] No runtime third-party requests (fonts self-hosted by next/font, no CDNs, no analytics).
- [ ] CSP and security headers in `next.config.ts` unchanged or stricter.
- [ ] No personal data in URLs, logs, toasts or analytics.

## Verification evidence (paste in the report)
- [ ] `npm run lint`, `npx tsc --noEmit`, `npm run test`, `npm run build` output.
- [ ] Playwright at 1440x900 and 390x844: screenshots reviewed, console clean, no overflow.
- [ ] Keyboard-only walk-through and reduced-motion check done.
