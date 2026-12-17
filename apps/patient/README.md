# SlotSense AI patient web app (`apps/patient`)

The public web address of a hospital that uses SlotSense AI, for patients and families. Next.js 16 (App Router),
React 19, Tailwind CSS 4; tokens and primitives from `packages/ui`.

Today it has the shell and the home page: the hospital's name, front desk number, desk hours and address. Booking,
doctors and documents are separate stories; a page that does not exist yet is not linked.

## Which hospital

`proxy.ts` asks `GET /api/patient/v1/tenant` with the visitor's own `Host` and hands the answer to the page. The answer
is kept for 60 seconds per host. Nothing else decides the hospital: no path, query, cookie or other header.

| The API says | The visitor gets |
|---|---|
| 200 | The hospital's page |
| 404 problem | One neutral page with status 404 that names no hospital |
| anything else, or no answer in 6 s | "Not available right now" with a support reference, status 503, and one `tenant_lookup_failed` log line |

## Adding a page

1. Put it in `app/[lang]/(inner)/<address>/page.tsx`; the header, the language switch and the footer with the hospital's
   number come from the layout. `hospitalContext()` gives the hospital, the language and the texts.
2. Add its address to `PAGES` in `lib/pages.ts`. The proxy answers every address that is not in the list with a 404, and a
   test fails while a page is missing from it.
3. Write its texts in `packages/i18n/messages/en.json` and `hi.json` in plain words; a native speaker reviews the Hindi.
   A client component gets its texts as props, so that no catalogue is sent to the phone.

The language comes from the path (`/hi/...`), else the `ss_lang` session cookie, else the hospital's default, else the
browser. Every page must read well without JavaScript: many phones and connections are slow.

## Run and check (PowerShell)

```powershell
npm ci                  # in the repository root: one install for every app and package
Set-Location apps/patient
npm run dev             # http://<a registered host>.localhost:3400; the API is on 127.0.0.1:8000 or API_PORT
npm run lint
npx tsc --noEmit
npm run test            # unit and component tests (Vitest)
npm run build
npm run test:e2e        # Playwright against the standalone build (run after build)
```

A local address needs a row in `platform.tenant_domains` (kind `patient_web`, status `active`) for an active tenant.
Use a name that ends in `.localhost`: browsers resolve it to this machine without a hosts file.

The end-to-end tests start a small stand-in for the API, so they need no database. To run them against a real API, set
`PATIENT_E2E_API_PORT` and `PATIENT_E2E_HOST`.

## Configuration

Read when the server starts, not when it is built. `.env.example` lists every variable.

| Variable | Purpose |
|---|---|
| `API_PORT` | The API on this machine (development, local demo). This server then also forwards `/api/patient/v1/*` to it |
| `API_ORIGIN` | The API inside the network (cloud). The edge routes the browser's `/api/*` calls, so this server forwards nothing |
| `HOSTNAME`, `PORT` | Where `npm run start` listens (defaults 0.0.0.0 and 3000). For this machine only use `localhost`: the server refuses to start with `127.0.0.1`, because Next.js then loses the visitor's host |
