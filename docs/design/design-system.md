# SlotSense AI design system (staff dashboard)

The single source of truth for tokens, components, motion and the review checklist is the project skill
[`.claude/skills/slotsense-design/`](../../.claude/skills/slotsense-design/SKILL.md). This page records how
the staff dashboard (`apps/web`) applies it. Since 2026-12-12 the product is branded **SlotSense AI** and
follows DynPro's visual language (navy, violet-to-orchid, electric blue; Stack Sans Headline and Stack Sans
Text). The public product site (`apps/site`) uses the same tokens.

The dashboard is used all day by receptionists and admins at a hospital or clinic front desk: a lit room,
a desktop or tablet that patients at the counter can see, frequent interruptions. So:

- **Legible first.** Stack Sans Text for UI text, Stack Sans Headline for titles; times, counts and
  references use tabular numerals. (Until 2026-12-11 the dashboard used Atkinson Hyperlegible; it was
  replaced to match the brand. Check look-alike characters such as 0/O and 1/l/I in references during
  design QA.)
- **Calm by default, unmistakable when it matters.** Cool light canvas, white cards and a deep navy
  sidebar; colour is spent on state. An emergency alert is clearly different without flashing or sirens.
- **Forgiving.** Anything that removes an item or cannot be undone asks first, keeps what the user typed
  when something fails, and says what to do next.
- **No scroll effects.** Motion is limited to 150-250 ms CSS transitions and a short page entry; GSAP and
  Lenis are used only on the public site.

Tokens live in [`packages/ui/src/styles.css`](../../packages/ui/src/styles.css) as CSS variables exposed to
Tailwind v4 through `@theme inline` (`bg-status-attention-bg`, `bg-sidebar`, `text-violet`,
`shadow-[var(--shadow-panel)]`, ...). Components never use raw hex values. Values and contrast ratios are
listed in [tokens.md](../../.claude/skills/slotsense-design/references/tokens.md).

## Status semantics

| Status | Colour family | Always shown with |
|---|---|---|
| Booked | blue | "Booked" label + calendar-clock icon |
| Completed | teal-green | "Completed" label + check icon |
| Cancelled | slate | "Cancelled" label + cross icon, struck-through time |
| No-show | amber | "No-show" label + user-x icon |
| Needs attention | gold | text reason + phone/alert icon |
| Emergency | red | text reason + alert icon, listed first |

## Accessibility rules

- WCAG 2.2 AA contrast for all text; 3:1 for input borders and focus rings.
- Focus is always visible: a 3 px violet `--ring` outline (5.9:1 on white); form fields add a violet border and soft halo.
- Status, validation and errors are never colour-only: text and icons always accompany them.
- Every input has a `<label>`; errors are linked with `aria-describedby`/`aria-invalid`; grouped choices (slots, patients) are native radio inputs in a `fieldset` with a `legend`.
- Live updates: toasts and loading states use `role="status"`/`aria-live`; errors use `role="alert"`.
- Skip link to the main content; one `h1` per page; sections are labelled by their headings.
- Reduced motion: animations and transitions are cut to near zero under `prefers-reduced-motion`.
- No patient names or phone numbers in the console, page titles or URLs. The phone lookup sends the number in a POST body (`POST /api/v1/patients/lookup`, D-41). The only patient-related value that can appear in a URL is a patient ID (UUID) typed into the activity-log filter, which the audit page keeps in its query string.
