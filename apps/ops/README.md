# SlotSense AI operations console (`apps/ops`)

For SlotSense AI's own operators, never for hospital or clinic staff. Next.js 16 (App Router), React 19, Tailwind CSS 4,
TanStack Query; tokens and primitives from `packages/ui`.

Today it has the sign-in, the shell, the session check and the security headers. An operator signs in with a password
and a code mailed to them (P3-S08-T03, D-69); the API sets the session cookie and the console never reads it. The
owner creates operators with `apps/backend/scripts/create_operator.py`; there is no sign-up.

## Run and check (PowerShell)

```powershell
npm ci                  # in the repository root: one install for every app and package
Set-Location apps/ops
npm run dev             # http://localhost:3300, /api/ops/v1 goes to 127.0.0.1:8000 or API_PORT
npm run lint
npx tsc --noEmit
npm run test            # unit and component tests (Vitest)
npm run build
npm run test:e2e        # Playwright against the standalone build (run after build; the API's answers are stubbed)
```

`npm run build` makes a standalone server in `.next/standalone` with only the files it needs, for the container image.
`npm run start` runs it; `PORT` (default 3000) and `HOSTNAME` (default 0.0.0.0) set the address.

| Variable | Purpose |
|---|---|
| `API_PORT` | Sends `/api/ops/v1/*` to FastAPI on this machine. Baked into a build. Leave it unset for the cloud, where the edge routes `/api/*` |
| `OPS_E2E_PORT` | Port the Playwright tests use (default 3300) |

## How a page is protected

1. `proxy.ts` runs before every page, prefetches included. Without a `__Host-ops_session` cookie it redirects to `/login`.
2. `app/(console)/layout.tsx` checks the cookie again on the server. Put every console page in the `(console)` group.
3. `components/session-gate.tsx` asks `GET /api/ops/v1/auth/me` and renders the page only after a valid answer. A 401
   leads to `/login`; any other answer, or none, keeps the console closed.

None of this replaces the API's own checks: the API decides what an operator may see and do on every request.

## Security headers

`proxy.ts` sends a Content-Security-Policy with a new nonce for every request: no inline script or style runs without
it. Every page is therefore rendered per request. Do not use `style="…"` in server-rendered markup; the policy blocks
it. `next.config.ts` adds the other headers (no framing, no referrer, `noindex`). Both come from `packages/config`.
HSTS belongs on the HTTPS terminator.
