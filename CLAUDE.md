# SlotSense AI - project rules

SlotSense AI is being built as a multi-tenant subscription SaaS for multispecialty hospitals and hospital
chains in India. Design every feature, existing or new, so it can be sold per tenant: tenant-scoped data,
per-tenant configuration instead of per-customer code, plan entitlements, usage metering, audit per tenant.

## Git
- All work happens on the `dev` branch (or short branches merged into `dev`). Never commit to, merge into
  or push `main`. Push `dev` only when asked.

## UI and UX
- Any user-interface work (apps/web dashboard, apps/site product site, components, styling, motion, UX
  review) goes to the `slotsense-ui-designer` agent, which preloads the `slotsense-design` skill in
  `.claude/skills/slotsense-design/`. If you do the work directly, follow that skill and its references.
- Product name on screens: "SlotSense AI" only.

## Apps
- `apps/backend`: FastAPI, Telegram bot, reminders (Python, uv). CI: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, `uv run pytest -q`.
- `apps/web`: staff dashboard (Next.js 16). Checks: `npm run lint`, `npx tsc --noEmit`, `npm run test`, `npm run build`.
- `apps/site`: public product site (Next.js 16, GSAP + Lenis). Checks: `npm run lint`, `npx tsc --noEmit`, `npm run test`, `npm run build`.
