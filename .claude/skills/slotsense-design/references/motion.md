# Motion

## Principles

1. Motion explains change (something opened, moved, was saved) or tells the product story. Nothing moves
   just to decorate.
2. Everything is readable with JavaScript off and with `prefers-reduced-motion: reduce`: content is in the
   server HTML; animations only add `from` states inside `gsap.matchMedia("(prefers-reduced-motion: no-preference)")`.
3. Animate `transform` and `opacity` only. No animating width, height, top or left.

## Dashboard (`apps/web`)

- CSS transitions only: 150 ms for hover/press, 200-250 ms for panels and dialogs (`tw-animate-css`),
  easing `cubic-bezier(0.2, 0, 0, 1)`. Exits faster than entries.
- No smooth scrolling, no scroll-triggered effects, no parallax. Staff use it all day.

## Site (`apps/site`): "A day at the front desk"

The homepage is one story told by scrolling through a hospital day, 07:00 to 21:00. A fixed day rail on
the left shows the current hour and the chapters; the page light shifts from morning white-lavender to
evening navy as the day passes. That shift is the one bold idea - keep every other effect secondary.

| Tool | Use |
|---|---|
| `lenis` | Smooth wheel scrolling, synced to ScrollTrigger; disabled under reduced motion. |
| `gsap` + `ScrollTrigger` | Pinned chapters, scrubbed timelines, progress of the day rail. |
| `gsap` `SplitText` | Line and word reveals for headings and the problem statement. |
| `@gsap/react` `useGSAP` | Scoped animations with automatic cleanup in React. |

Timing: reveals 0.8-1.1 s `power3.out`/`expo.out`, staggers 0.04-0.08 s, scrubbed scenes `scrub: 0.6`.
Hover: magnetic buttons (max 6 px pull), spotlight cards, slot cells lift 2 px. Keyboard: `J`/`K` move to
the next/previous chapter, keycaps in the rail press visibly; never override arrow keys, Space or Tab.
Pin only at >= 1024 px wide, where copy and illustration sit side by side; narrower screens play scenes as simple reveals.

Performance budget: animation code only in client islands; no images heavier than 200 KB; no layout shift
(CLS < 0.1); 60 fps on a mid-range laptop - check with the Performance panel when adding a scene.

GSAP licence: "Standard no-charge" licence by Webflow (gsap.com/standard-license, effective 2025-04-30);
commercial use allowed; prohibited only for no-code visual animation builders. Keep its notices intact.
