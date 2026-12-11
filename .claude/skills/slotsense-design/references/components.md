# Components and copy

## Dashboard (`apps/web`)

- **Shell.** Navy sidebar (16 rem) with the SlotSense AI mark, workspace (clinic) name when the user may
  read it, grouped navigation ("Daily work", "Clinic admin"), user card and sign-out at the bottom. Active
  item: `#232856` fill, white text, 3 px violet-to-orchid edge, `aria-current="page"`. Mobile: top bar +
  left sheet with the same navigation. Keep the "Skip to content" link.
- **Page header.** Title in Stack Sans Headline 28 px, one-line description, actions on the right; on
  mobile actions wrap under the title. No eyebrows, no gradient text.
- **Buttons.** `default` navy fill; `outline` white with `--input` border; `ghost`; `destructive` tinted;
  `link` blue. Height 40 px (44 px `lg`), radius 10 px, visible focus ring. Loading = spinner + verb in
  progress ("Saving..."), button disabled.
- **Cards and panels.** White, 16 px radius, 1 px `--border`, panel shadow. Card headers use a 1 px
  divider, not a grey fill. Group related settings; don't nest cards.
- **Tables and lists.** Row height >= 48 px, tabular numbers, sticky header on long lists, hover tint
  `--muted`, selection with violet edge. Pagination shows "x-y of z".
- **Forms.** Visible labels above fields, helper text below, errors under the field in destructive text
  with an icon; first invalid field receives focus on submit. Never placeholder-only labels.
- **Status pills.** Text + icon + tint (status table in tokens.md). Never colour alone.
- **States.** Loading: skeletons shaped like the content. Empty: one sentence on what will appear and
  the primary action. Error: what failed, what to do, "Try again", and the request id for support.
- **Dialogs.** 20 px radius, overlay shadow, focus trapped, Escape closes, destructive actions confirm
  with the object name ("Cancel Ravi Kumar's 10:30 appointment?").

## Site (`apps/site`)

- **Header.** Fixed, transparent over the hero, white with a hairline and blur after 24 px of scroll.
  Product mark left, chapter links centre (desktop), "Sign in" (ghost) and "Book a demo" (navy) right.
- **Chapters.** Each section is one moment of a hospital day (see motion.md). One eyebrow (time + topic),
  one H2, one supporting paragraph, one visual. Labels "Live" or "Roadmap" on every capability.
- **Cards.** DynPro-style tinted panels (`--periwinkle-100`, 20 px) or navy stages (24 px) with a
  cursor spotlight on hover (pointer: fine only).
- **Statistics.** Large numbers in the data gradient or blue-700 with the source linked underneath.
- **Footer.** Floating white card (24 px radius) on the brand glow, like dynpro.com.
- **Integrations.** Partner names as text chips, never third-party logos (trademark rules).

## Copy rules

- Sentence case everywhere except site eyebrows. Active voice. Name things by what the user does.
- Same verb through a flow: button "Book appointment" -> toast "Appointment booked".
- Numbers: 24-hour times in the dashboard ("14:30"), Indian digit grouping for money ("Rs 1,25,000"),
  dates as "Fri 12 Dec".
- No exclamation marks in errors, no apologies, no blame. Say what happened and what to do next.
