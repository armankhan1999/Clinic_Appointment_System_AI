# Tokens

Source: computed styles on https://www.dynpro.com/ read with Playwright on 2026-12-11 (Framer site,
`:root` colour tokens plus text styles). Derived values are marked "derived" and were chosen to pass
WCAG AA; ratios below were computed with the WCAG 2.x formula.

## Brand primitives (measured on dynpro.com)

| Name | Hex | Where DynPro uses it |
|---|---|---|
| navy-950 | `#0E1038` | Deep panels (token `#0e1038e6`) |
| navy-900 | `#11183D` | Primary buttons, nav text, headings (token) |
| ink-800 | `#0F2A44` | Body copy (DynPro sets it at 80 % alpha) |
| ink-heading | `#1A103F` | Hero heading colour |
| violet-600 | `#693CF4` | Eyebrow gradient start, accents (token) |
| violet-700 | `#4508F6` | Hero gradient-text start |
| orchid-500 | `#C360B3` | Eyebrow gradient end (token) |
| orchid-600 | `#C439AA` | Hero gradient-text end |
| blue-600 | `#0F59EB` | Links, "Get in touch" outline button, eyebrows (token) |
| blue-700 | `#0542F9` | Large statistics |
| blue-500 | `#1470E6` | Statistic scale |
| sky-500 | `#239FD2` | Statistic scale |
| teal-400 | `#38D7BC` | Statistic scale start |
| periwinkle-100 | `#E7ECFF` | Soft panels (20 px radius) |
| indigo-400 | `#595E9E` | Social icon tiles |
| red-600 | `#D0333A` | Brand red (token) |

Gradients:
- `--gradient-brand-text`: `linear-gradient(90deg, #4508F6, #C439AA)` (hero phrase).
- `--gradient-eyebrow`: `linear-gradient(90deg, #693CF4, #C360B3)`.
- `--gradient-glow`: radial lavender/orchid/violet washes on white (`#E9DDFF`, `#F3D3EE`, `#8B6BFF` at low alpha).
- `--gradient-data`: `#38D7BC -> #239FD2 -> #1470E6` (numbers that grow).

## Semantic tokens (dashboard `apps/web/app/globals.css`)

| Token | Value | Notes / contrast |
|---|---|---|
| `--background` | `#F5F6FB` (derived, cool canvas) | never cream |
| `--foreground` | `#11183D` | 15.9:1 on canvas |
| `--card` / `--popover` | `#FFFFFF` | |
| `--muted` | `#ECEEF6` (derived) | |
| `--muted-foreground` | `#4E5672` (derived) | 6.7:1 canvas, 7.3:1 white, 6.3:1 on muted |
| `--border` | `#E1E4F0` (derived) | decorative dividers only |
| `--input` | `#8A90AB` (derived) | 3.15:1 control boundary on white |
| `--ring` | `#693CF4` | 5.9:1 on white |
| `--primary` | `#11183D` | white text 17.2:1 |
| `--primary-soft` | `#EEEBFF` (derived) | active nav/tint; violet text `#5B2EE6` 6.0:1 |
| `--accent-violet` | `#693CF4` | focus, active indicators, selection |
| `--link` | `#0F59EB` | 5.8:1 white, 5.3:1 canvas |
| `--destructive` | `#B4232A` (derived) | 6.5:1 on white |

Status (text / tint / edge; text pairs all >= 5.8:1, edges >= 3:1 on white):

| Status | Text | Tint | Edge |
|---|---|---|---|
| booked | `#0B47C2` | `#E8EEFF` | `#0F59EB` |
| completed | `#0C6656` | `#E2F6F1` | `#1FA58C` |
| cancelled | `#555C74` | `#F0F1F6` | `#868CA7` |
| no-show | `#8A4B08` | `#FDF1E3` | `#C46A10` |
| attention | `#7A4D00` | `#FFF5D6` | `#B07D00` |
| emergency | `#A3161D` | `#FDECEC` | `#D0333A` |

Sidebar (dark): background `#0E1038`, text `#C3C7E4` (11.0:1), muted `#8E93B8` (6.1:1), active item
background `#232856` with white text (13.9:1), active edge `--gradient-eyebrow`.

On navy surfaces use: teal `#38D7BC` (10.1:1), sky `#239FD2` (6.1:1), blue `#5B8CFF` (5.8:1),
orchid `#D98BCB` (7.4:1), lavender `#B9A8FF` (8.8:1). Teal on white only as `#0B7A67` (5.3:1);
`#38D7BC` on white is 1.8:1 - never for text there.

## Typography

| Role | Family | Size / line-height / tracking | Weight |
|---|---|---|---|
| Site display | Stack Sans Headline | clamp(44px, 7vw, 96px) / 1.02 / -0.035em | 400 |
| Site H2 | Stack Sans Headline | clamp(34px, 4.4vw, 60px) / 1.08 / -0.025em | 400 |
| Site lead | Stack Sans Text | 18-20px / 1.6 | 400 |
| Eyebrow (site only) | Stack Sans Text | 13-14px / 1.2 / +0.11em, uppercase | 500 |
| Dashboard page title | Stack Sans Headline | 28px / 1.2 / -0.02em | 500 |
| Dashboard section title | Stack Sans Headline | 18-22px / 1.3 / -0.01em | 500 |
| Body | Stack Sans Text | 16px / 1.5 | 400 |
| UI label / nav | Stack Sans Text | 14-15px / 1.45 | 500 |
| Caption | Stack Sans Text | 13px / 1.35 | 400-500 |

Numbers in tables, times and counts use `font-variant-numeric: tabular-nums` (`.tabular` / `<time>`).

## Space, radius, depth

- Spacing: 4 px base (Tailwind scale). Dashboard gutters 16/24/32 px; site sections 96-160 px vertical.
- Radius: `sm 6px` (chips, kbd), `md 10px` (buttons, inputs), `lg 12px`, `xl 16px` (cards),
  `2xl 20px` (dialogs, DynPro panels), `3xl 24px` (site stages, footer card), full (status pills).
- Shadows are navy-tinted, never grey: panel `0 1px 2px rgb(17 24 61 / .05), 0 1px 3px rgb(17 24 61 / .06)`;
  raised `0 12px 32px -12px rgb(17 24 61 / .18)`; overlay `0 24px 64px -16px rgb(17 24 61 / .35)`.
