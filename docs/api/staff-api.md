# Staff API contract (v1)

Source of truth for the dashboard (`apps/web`) and the FastAPI implementation (`apps/backend/src/clinic/api/routes_*.py`). Design background: [`../architecture/api-and-auth.md`](../architecture/api-and-auth.md). Generated OpenAPI (`/api/v1/openapi.json`) and Swagger UI (`/api/v1/docs`) are served only when `ENV=development`; if this document and the code disagree, this document wins and the code is fixed. Every route, request model and response shape below was compared with `routes_auth.py`, `routes_staff.py`, `routes_admin.py` and the services behind them on 2026-11-05 (commit 3938155).

## Conventions

- Base path `/api/v1`. The browser calls the **Next.js origin**; `next.config.ts` rewrites `/api/v1/*` to `http://127.0.0.1:${API_PORT}/api/v1/*` (same origin, no CORS). The API listens on `127.0.0.1` only.
- JSON in and out, UTF-8. Requests are strict (P7-S10-AC1): an unknown body field or query parameter, a wrong type (`"5"` is not a number, `1` is not a boolean) or a value outside the limits below → `422`, and nothing is written. Text is trimmed before its length is checked, except passwords. In a `PATCH`, leave a field out to keep its value; `null` → `422`. Timestamps are ISO 8601 **UTC** (`2030-01-09T04:00:00Z`), with one exception: slot starts (`Slot.start` and `details.alternatives`) carry the clinic's UTC offset (`2030-01-09T09:30:00+05:30`); they name the same instant and can be sent back unchanged as `start`. Dates are `YYYY-MM-DD` in the clinic time zone; every appointment and slot also carries a display label in clinic time (`"time_label": "9:30 AM"`), so the UI never converts time zones itself. A booking `start` must include an offset.
- IDs are UUID strings. Appointment references look like `APT-000123` (at least 6 digits).
- Auth: an HttpOnly session cookie `clinic_session` (SameSite=Lax, Path=/, Max-Age 12 hours, Secure when `ENV=production`). Every request except `POST /auth/login` and the health checks (`/healthz`, `/readyz`, outside `/api/v1`) needs it; without a valid session → `401 UNAUTHENTICATED`.
- CSRF: every request other than `GET`, `HEAD` and `OPTIONS` (in this API: every `POST`, `PUT`, `PATCH`, `DELETE` except `POST /auth/login`) must send header `X-CSRF-Token` with the value from `GET /auth/me` or the login response. Missing or wrong → `403 FORBIDDEN` with `details.reason = "csrf"` (a role refusal has no `reason`), so the UI refreshes the token and retries only in that case (D-30).
- Idle timeout: a session ends after 60 minutes without activity and 12 hours after login, whichever comes first. A `GET` with `X-Background-Refresh: 1` is authenticated but does not count as activity (D-29); the dashboard sends it on any `GET` made after 60 s without user input. The event streams (`GET /attention/events`, `GET /events`) never count as activity either, because an EventSource cannot send that header: the route itself is declared `activity=False`. Activity is recorded at most once a minute.
- Roles: `receptionist` (R) and `admin` (A). Admin can do everything a receptionist can. Wrong role → `403 FORBIDDEN`; the UI hides admin screens, but the API is the enforcement point (E6-S1-AC4).
- Lists are paginated with `?page=1&page_size=50` (page 1–92233720368547758, page_size 1–100, default 50) and return `{"items": [...], "page": 1, "page_size": 50, "total": 123}`: `/audit`, `/faq`, `/staff-users`. The short lookups `GET /doctors`, `POST /patients/lookup` and `GET /doctors/{id}/leaves` return `{ "items": [...] }` only.
- Weekdays are numbered 0 = Monday to 6 = Sunday.
- Every response has `X-Request-ID` (the incoming value when it matches `^[A-Za-z0-9-]{8,64}$`, otherwise a new one).

### Error envelope

```json
{ "error": { "code": "SLOT_TAKEN", "message": "Human readable message", "request_id": "…", "details": { } } }
```

`details` is present only when it has content.

A `422` is also RFC 9457 problem details (`Content-Type: application/problem+json`): the same body carries `error` and the members below, so clients of the envelope keep working while they move to `errors[]`.

```json
{
  "type": "urn:slotsense:problem:validation-error", "title": "Invalid request", "status": 422,
  "detail": "Please check these fields: body.patient.phone", "instance": "/api/v1/appointments",
  "code": "VALIDATION_ERROR", "request_id": "…", "retryable": false,
  "errors": [{ "pointer": "/patient/phone", "code": "too_long", "message": "Length must be at most 30." }],
  "error": { "code": "VALIDATION_ERROR", "message": "…", "request_id": "…", "details": { "fields": ["body.patient.phone"] } }
}
```

`pointer` is a JSON Pointer into the body, `/name` for a query or path parameter, or `""` for the whole body. `code` is one of `required`, `unknown_field`, `null_not_allowed`, `wrong_type`, `too_short`, `too_long`, `out_of_range`, `invalid_format`, `not_allowed`, `invalid_json`, `invalid_value` (a rule a service checks). At most 100 errors are listed. The submitted values are never repeated, and a rejected path value appears in `instance` as its name, for example `{leave_id}`.

| HTTP | `code` values |
|---|---|
| 400 / 422 | `VALIDATION_ERROR`. Request validation (422) gives `details.fields`, a list of field paths (never the submitted values); a rule checked by a service (422) may give `details.fields` or `details.weekday` |
| 401 | `UNAUTHENTICATED` |
| 403 | `FORBIDDEN` (`details.reason = "csrf"` for a CSRF failure) |
| 404 | `NOT_FOUND` (also for unknown routes) |
| 405 | `METHOD_NOT_ALLOWED` |
| 409 | `SLOT_TAKEN` (`details.alternatives` when free slots exist), `SLOT_UNAVAILABLE`, `LIMIT_REACHED` (`details.reason` on staff bookings), `ALREADY_CANCELLED`, `CONFLICT` (`details.affected` for a leave that needs confirmation) |
| 423 | `ACCOUNT_LOCKED` (`details.locked_until`) |
| 429 | `RATE_LIMITED` |
| 500 | `ERROR` (no internals; the request id is the support reference) |

## Shared shapes

```ts
type Role = "receptionist" | "admin";
type StaffUser = { id: string; username: string; display_name: string; role: Role; active: boolean };
type PatientRef = { id: string; full_name: string; phone: string | null; telegram: boolean };  // telegram: linked, so reminders and notices reach them (D-47)          // after deletion: "Deleted patient", null
type ReminderStatus = "pending" | "sent" | "failed" | "skipped" | null;             // null = no reminder row yet
type Appointment = {
  id: string; reference: string; doctor_id: string; doctor_name: string;
  start: string; end: string;                                                         // UTC
  date: string; time_label: string;                                                   // clinic-time labels
  status: "booked" | "cancelled" | "completed" | "no_show";
  source: "bot" | "staff";
  patient: PatientRef;
  reminders: { "24h": ReminderStatus; "2h": ReminderStatus };
  patient_confirmed: boolean;                                                         // E4-S3-AC1
  staff_attention: { reason: "notification_failed" | "reminder_failed"; at: string } | null; // E4-S4-AC2
  can_mark_attendance: boolean;  // start has passed and status is booked, completed or no_show (E6-S5)
};
type Slot = { start: string; time_label: string };                                  // start carries the clinic offset
```

## Endpoints

### Auth (E6-S1)

| Method & path | Role | Request | Response |
|---|---|---|---|
| `POST /auth/login` | public; 10 attempts per minute per client, then `429 RATE_LIMITED` | `{ username: 1–80 chars, password: 1–256 chars }` | `200 { user: StaffUser, csrf_token }` + cookie. Wrong credentials, unknown user or deactivated account → `401` with the same message. The 5th failure within 15 minutes locks the name for 15 minutes; while locked → `423` with `details.locked_until` (unknown names are locked the same way). |
| `POST /auth/logout` | R (needs CSRF) | — | `204` (session revoked, cookie cleared) |
| `GET /auth/me` | R | — | `200 { user: StaffUser, csrf_token }` |

### Daily work (receptionist)

| Method & path | Request | Response | Source |
|---|---|---|---|
| `GET /schedule?date=YYYY-MM-DD` | `date` required | `{ date, doctors: [{ doctor_id, name, specialty, appointments: Appointment[] }] }` — every **active** doctor ordered by name, with that day's appointments of all statuses ordered by start | E6-S2-AC1/AC2 |
| `GET /clinic/today` | — | `{ date: "YYYY-MM-DD", timezone }` (IANA name) — today in the clinic's time zone; the dashboard uses it for Today, booking dates, leave days and the metrics week instead of the PC's clock (it falls back to the PC's date only until the first answer arrives) | review L4, D-40 |
| `GET /attention` | — | `{ tickets: [{ id, reason, created_at, patient: PatientRef \| null, branch_id, branch_name }], alerts: [{ id, created_at, patient: PatientRef \| null, telegram_user_id: number \| null, branch_id, branch_name, escalated_at }], flagged: Appointment[] }` — open tickets and unacknowledged alerts of the caller's branches, oldest first, plus those with no branch (`branch_id` `null`: "Branch not chosen", shown to every desk that may settle them); every appointment with `staff_attention` set, by start. `telegram_user_id` is filled only when the sender has no patient record; a ticket's `patient` is `null` while the chat's person is unknown; `escalated_at` is set when nobody acknowledged the alert within `emergency.escalation_minutes` | E6-S2-AC3, E5-S3-AC3, E4-S4-AC2, E01-S06-AC1–AC3 |
| `GET /attention/events` | — | `text/event-stream`: `event: attention` with `{ server_time }` whenever the tickets or alerts the caller may settle appear, move, escalate or are settled; a `: ping` comment every 15 s. The scope is the session's branches, never a branch the browser names; the stream ends after 5 minutes and the browser reconnects, and the page keeps its 30 s refresh while the stream is down | E01-S06-T03 |
| `GET /doctors?active=true` | `active` optional; omitted → all doctors | `{ items: [{ id, name, specialty, active }] }`, ordered by name | E6-S4 |
| `GET /availability?doctor_id=&date=` | both required | `{ date, slots: Slot[] }` — the bot's slot computation (schedule − leave − booked − past starts, inside the booking window). A date outside the window gives `slots: []`. Unknown or inactive doctor → `404`. Per-patient limits are checked only when booking | E6-S4 |
| `POST /patients/lookup` | `{ phone: 3–30 chars }` | `{ items: PatientRef[] }` — exact match on the normalised phone (numbers without a country code are read as Indian, region `IN`), excluding deleted patients; never a full listing. Unparseable number → `422`. A POST body keeps the number out of URLs and any log that records them; `GET /patients?phone=` no longer exists (`404`) (review L1, D-41) | E6-S4-AC1 |
| `POST /appointments` | `{ doctor_id, start, patient: { id } \| { full_name: 1–60 chars, phone: 3–30 chars, verbal_consent: true } }` | `201 Appointment` (`source: "staff"`), through the same booking rules as the bot: a grid slot inside the booking window, not in the past, and the per-patient limits. `409 SLOT_TAKEN` from the same database rule as the bot (E6-S4-AC2), with `details.alternatives` (up to 3 nearest free starts); `409 SLOT_UNAVAILABLE` for a time that is not a free slot; `409 LIMIT_REACHED` with `details.reason` = `same_doctor_same_day` (the patient already has a booking with this doctor that day) or `max_upcoming` (the patient holds the maximum number of upcoming bookings), so the dashboard can say which rule applies; `404` for an unknown or inactive doctor or an unknown or deleted patient. New patient: `verbal_consent` must be `true`, the name 2–60 characters of letters, spaces, hyphens, apostrophes or dots (no digits), and the phone a valid number, else `422`; a phone that already belongs to a patient → `409 CONFLICT` (look them up instead) | E6-S4-AC1/AC2, GAP-10 |
| `POST /appointments/{id}/cancel` | `{ reason }` (1–200 chars) | `200 Appointment`; queues a Telegram notice when the patient has a Telegram link. Not bound by the bot's cut-off (GAP-21). Already cancelled → `409 ALREADY_CANCELLED`; completed or no-show → `409 CONFLICT` | E6-S4-AC3, E4-S4-AC1 |
| `POST /appointments/{id}/attendance` | `{ status: "completed" \| "no_show" }` | `200 Appointment`. Before the start time → `409 CONFLICT`; a cancelled appointment → `409 CONFLICT`; a receptionist changing an existing mark → `403 FORBIDDEN` (only an admin can switch completed ↔ no_show, GAP-22) | E6-S5 |
| `POST /appointments/{id}/clear-attention` | — | `200 Appointment` (the flag is removed) | E4-S4-AC2 |
| `POST /tickets/{id}/resolve` | — | `200 { id, status: "resolved", resolved_by, resolved_at }`; resolving an already resolved ticket returns it unchanged | E5-S4-AC2 |
| `GET /tickets/{id}/move-targets` | — (`tickets.resolve`) | `200 { items: [{ id, name }] }`: the active branches an open ticket may move to, other than its own: every branch of its record group, or every branch when the hospital shares records or the ticket and its chat have neither a person nor a branch yet | E01-S06-T04 |
| `POST /tickets/{id}/move` | `{ branch_id, reason: 3–500 chars }` (`tickets.resolve`) | `200 { id, status, branch_id }`: an open ticket and its chat go to the branch (their work queue is cleared), audit `handoff.moved` with from and to branch and the reason's SHA-256 only. `404` for a ticket outside the caller's reach, a chat at a branch the caller does not reach, an inactive or unknown branch, or a branch of another record group than the ticket's person (or, with no person, than the branch the ticket or chat is at); `409 CONFLICT` for a ticket that is not open; moving to its own branch changes nothing | E01-S06-AC4 |
| `POST /alerts/{id}/acknowledge` | — | `200 { id, acknowledged_by, acknowledged_at }`; repeating it returns the first acknowledgement and cancels the escalation timer | E5-S3-AC3, E01-S06-AC3 |

Unknown appointment, ticket or alert ids → `404 NOT_FOUND`.

### Administration (admin only)

| Method & path | Request | Response | Source |
|---|---|---|---|
| `POST /doctors` | `{ name, specialty }` (2–80 chars each) | `201 { id, name, specialty, active }` | IMP-01 |
| `PATCH /doctors/{id}` | `{ name?, specialty?, active? }` | `200` doctor; unknown id → `404` | IMP-01, E2-S1-AC2 |
| `GET /doctors/{id}/schedule` | `branch_id` optional | `{ doctor_id, version, branches: [{ branch_id, branch_name, managed_by_his, last_synced_at }], sessions: [{ id, branch_id, department_id, weekday: 0-6, start: "HH:MM", end: "HH:MM", slot_minutes, valid_from, valid_to, consult_mode, source, synced_at }] }` at the branches the caller may see, with `ETag` (the doctor's version). Any staff role; unknown doctor → `404` | E6-S3, E01-S04 |
| `PUT /doctors/{id}/schedule` | `If-Match` required; `{ branch_id, sessions: [{ department_id?, weekday, start, end, slot_minutes, valid_from?, valid_to? }], confirm_affected }` (at most 70; replaces that branch's in-person week; breaks = gaps) | `200 { roster, queued }` with the new `ETag`. `428`/`412` for a missing/stale version; `422` for a bad time, `end <= start`, `slot_minutes` outside 5–240 or a doctor not at the branch; `409 ROSTER_OVERLAP`, `TRAVEL_BUFFER_TOO_SHORT`, `MANAGED_BY_HIS`, or `AFFECTED_BOOKINGS` with `affected[]` when bookings fall outside the new hours and `confirm_affected` is false (with it they go to the front desk to reschedule; nothing is cancelled). Admins with `doctors.schedule.manage` | E6-S3-AC1/AC2, E01-S04 |
| `POST /doctors/{id}/schedule/preview` | `{ branch_id, sessions }` | `{ affected: [{ appointment_id, reference, branch_id, start, end }] }`: bookings the proposed week would leave outside its hours; writes nothing | E01-S04-AC4 |
| `GET /doctors/{id}/leaves` | — | `{ items: [{ id, date, reason, branch_id }] }`, ordered by date; `branch_id` null means every branch | E6-S3, E01-S04 |
| `POST /doctors/{id}/leaves/preview` | `{ date, branch_id? }` | `{ affected: Appointment[] }` — the doctor's booked appointments that day, at that branch when one is named | E6-S3-AC3, E01-S04-AC3 |
| `POST /doctors/{id}/leaves` | `{ date, reason: 1–200 chars, confirm_affected?: boolean = false, branch_id? }` | `201 { leave: { id, date, reason, branch_id }, cancelled: Appointment[] }`. Without `branch_id` the leave covers every branch and needs the schedule permission at each branch the doctor works at (`403` otherwise); with one it needs only that branch and touches only its bookings (a branch outside the caller's reach, or one the doctor does not work at → `404`). Publishes `leave.added`. If bookings are affected and `confirm_affected` is false → `409 CONFLICT` with `details.affected` (Appointment list). Leave already recorded that day → `409 CONFLICT`. Unknown doctor → `404`. On confirm, affected bookings are cancelled and notices queued for patients with a Telegram link | E6-S3-AC3, E4-S4 |
| `DELETE /doctors/{id}/leaves/{leave_id}` | — | `204`; unknown leave → `404`. Bookings cancelled by that leave are not restored | E6-S3 |
| `GET /faq` / `POST /faq` / `PATCH /faq/{id}` / `DELETE /faq/{id}` | `{ topic, aliases: string[] (at most 20, each at most 1000 characters, default []), answer: 1–2000 chars }`; `topic` matches `^[a-z0-9_]{1,40}$`; PATCH takes any subset | entry `{ id, topic, aliases, answer, updated_at }`; list → paginated, ordered by topic. A topic another entry already uses → `409 CONFLICT`; unknown id → `404`; `DELETE` → `204` | IMP-02, E5-S1-AC3 |
| `GET /settings` / `PATCH /settings` | any subset of `clinic_name` (2–120), `phone` (3–30), `address` (3–300), `staff_hours_text` (3–120), `timezone`, `emergency_number` (2–20), `emergency_phrases` (1–100, each at most 1000 characters; entries without a letter or digit are dropped, and at least one must remain so emergencies are always recognised), `cutoff_minutes` (0–10080), `booking_window_days` (1–365), `max_upcoming_per_patient` (1–20), `max_per_doctor_per_day` (1–10), `morning_end`, `afternoon_end` (`HH:MM`) | the full settings object with those 13 fields. `422` for an unknown IANA time zone or `morning_end >= afternoon_end`. The bot picks up a change within 30 s (settings cache) | IMP-05 |
| `GET /audit?from=&to=&actor_type=&action=&patient_id=&page=&page_size=` | `from`/`to` are `YYYY-MM-DD` days in the clinic time zone, both inclusive; `actor_type` is one of `agent`, `staff`, `system`, `patient_button`; `action` (≤ 60 chars) matches exactly | paginated `{ id, ts, actor_type, actor_id, patient_id, action, args, result, latency_ms, request_id }`, newest first | E7-S2-AC3, IMP-03 |
| `GET /metrics/weekly?week_start=YYYY-MM-DD` | `week_start` required | `{ week_start, bookings_by_source: { bot, staff }, cancellations, per_doctor: [{ doctor_id, name, completed, no_show, no_show_rate }] }` for appointments starting in the 7 days from `week_start` (clinic time); `per_doctor` lists every doctor, active or not. Zeros, never an error, when empty; `no_show_rate = no_show / (completed + no_show)` rounded to 4 decimals, 0 when the denominator is 0 | E6-S6, GAP-24 |
| `GET /staff-users` / `POST /staff-users` / `PATCH /staff-users/{id}` / `POST /staff-users/{id}/unlock` | create `{ username, display_name, role, password }`: username 3–40 characters of `a-z 0-9 . _ -` (stored lower-case), display name 1–80, password 12–256; patch `{ display_name?, role?, active?, password? }` | `StaffUser & { locked_until: string \| null }` (`201` on create); list → paginated, ordered by username. A weak password or invalid username → `422`. A password reset ends all of that user's sessions; deactivation and role changes apply on their next request. Deactivating or demoting your own account → `409 CONFLICT`. Unknown id → `404`. Unlock clears the lockout and the failure count; a username that is already taken (ignoring case) → `409 CONFLICT` | IMP-04 |

### Organisation: branches, departments, holidays (Phase 2, E01)

RFC 9457 problems. Another tenant's id, or a branch outside the caller's scope, answers `404` with the same body as an
unknown id (E01-S01-AC3); a role without the permission answers `403` before anything is read. `ETag` is the row's
version, quoted; every `PATCH` needs `If-Match` (`428` without it, `412` when stale).

| Method & path | Permission | Request | Response | Source |
|---|---|---|---|---|
| `GET /branches` | `organisation.read` | — | `{ items: Branch[] }`: the branches in the caller's scope | E01-S01 |
| `GET /branches/{id}` | `organisation.read` | — | `Branch` with `ETag` | E01-S01-AC3 |
| `PATCH /branches/{id}` | `branches.manage` at that branch | any of `code` (`^[a-z0-9_]{2,20}$`), `name` (1–120), `kind`, `address` (1–500), `city` (1–80), `state_code` (`^[A-Z]{2}$`), `pincode` (`^[1-9][0-9]{5}$`), `phone` (4–30), `timezone`, `hfr_id`, `map_url` (`https://`) | `Branch` with `ETag`; bad fields → `422` with one `errors[]` entry per field (pointer `/pincode`, `/state_code`, ...) | E01-S01-AC2 |
| `POST /branches` | `organisation.manage`; plan feature `F1.chain`; `Idempotency-Key` | `{ code, name, kind?, address, city, state_code, pincode, phone, timezone?, hfr_id? }` | `201 Branch` in status `setup` | E01-S02-AC1 |
| `POST /branches/{id}/activate` | `organisation.manage` | — | `Branch`; open go-live items → `409 GOLIVE_CHECKLIST_INCOMPLETE` with `open_items: [{ item_code, status }]`; over the plan's facilities → `409 PLAN_LIMIT_REACHED` with `limit_value` and `upgrade_url` | E01-S02-AC2, AC3 |
| `POST /branches/{id}/deactivate` | `organisation.manage` | — | `Branch`; booked future appointments → `409 BRANCH_HAS_FUTURE_APPOINTMENTS` with `count` | E01-S02-AC4 |
| `GET /departments` | `organisation.read`; plan feature `F1.departments` (else `403 FEATURE_NOT_IN_PLAN`) | — | `{ items: [{ id, code, name, specialty_code, is_emergency, status, branch_ids, doctor_count, names, missing_languages, version }], starter: [{ code, name }] }` | E01-S03-AC1 |
| `POST /departments` | `departments.manage`; `Idempotency-Key` | `{ specialty_code? \| code + name, is_emergency?, branch_ids? }` | `201 Department`; doctors whose specialty matches (case-insensitive) are linked | E01-S03-AC1, AC2 |
| `PATCH /departments/{id}` | `departments.manage`; `If-Match` | any of `name`, `is_emergency`, `status` (`active`/`inactive`), `branch_ids`, `names: [{ locale, name }]` | `Department` with `ETag`; an inactive department is hidden from booking, its appointments stay | E01-S03-AC3 |
| `DELETE /departments/{id}` | `departments.manage` | — | `204`; doctors or appointments use it → `409 DEPARTMENT_IN_USE` | E01-S03-AC3 |
| `GET /departments/mapping-review` | `organisation.read` | — | `{ items: [{ doctor_id, doctor_name, specialty }] }`: doctors whose specialty matched no department; nothing is guessed | E01-S03-AC2 |
| `POST /departments/{id}/doctors` | `departments.manage` | `{ doctor_id }` | `Department`: the review's decision | E01-S03-AC2 |
| `GET /holidays?from=&to=&branch_id=` | `organisation.read` | days `YYYY-MM-DD`, at most 400 days apart (else `422`, pointer `/to`) | `{ items: [{ id, branch_id, date, name, kind, open_from, open_to }] }`: hospital-wide days (`branch_id` null) and those of branches in scope | E01-S04 |
| `POST /holidays` | `organisation.manage` for a hospital-wide day, `branches.manage` at the branch otherwise | `{ branch_id?, date, name: 1–120, kind: closed \| reduced_hours, open_from?, open_to? }`; reduced hours need both times, closing after opening; a closed day has none | `201 Holiday`; the same day twice for the same place → `409 HOLIDAY_EXISTS`. Slots that day follow it; existing bookings stay | E01-S04 |
| `DELETE /holidays/{id}` | as for `POST` | — | `204`; unknown or out-of-scope id → `404` | E01-S04 |
| `GET /availability/earliest?department_id=&days=&per_branch=&near_branch_id=&near_latitude=&near_longitude=&language=` | `appointments.book`; plan feature `F1.chain` | `days` 1–31 (default 7), `per_branch` 1–10 (default 3); the caller's area as a branch or as a point, not both; `language` a BCP 47 tag such as `hi` | `{ order_rule: "time_distance_language", branches: [{ branch_id, branch_name, time_zone, distance_km, availability_unconfirmed, slots: [{ doctor_id, doctor_name, department_id, start, end, language_match, bookable, availability_unconfirmed }] }] }`. Only branches where the caller's roles reach the department. One neutral order: earliest time, then distance, then language; fees, payments and placements are no input. HIS branches whose slots could not be confirmed say `availability_unconfirmed`. An unknown area → `422` | E01-S08 |
| `GET /fee-items?branch_id=&central=&department_id=&doctor_id=&visit_type=&on=&cursor=&limit=` | any staff role | filters optional; `limit` 1–200 (default 50) | `{ items: [{ id, branch_id, department_id, doctor_id, visit_type, fee_paise, currency, tax_rate_bp, follow_up_window_days, effective_from, effective_to, source, synced_at, version, read_only }], next_cursor }` | E01-S05 |
| `POST /fee-items` | `fees.manage`; `Idempotency-Key` | `{ visit_type: new \| follow_up \| teleconsult \| procedure, fee: rupee text such as "500" or "1250.50", effective_from, effective_to?, branch_id?, department_id?, doctor_id?, tax_rate_bp: 0–10000, follow_up_window_days?: 1–365 }` | `201 FeeItem` with `ETag`. The amount is stored as integer paise; any other text → `422` | E01-S05-AC1, AC2 |
| `PATCH /fee-items/{id}` | `fees.manage`; `If-Match` | any of `fee`, `tax_rate_bp`, `follow_up_window_days`, `effective_from`, `effective_to` | `{ item, previous }`: `previous` is the row the change ended when it started a new dated one, else `null`; a row whose `source` is the HIS → `409 MANAGED_BY_HIS` | E01-S05-AC3, AC4 |

Fee precedence, for a visit on a given day (`FeeMaster.fee_for`, the only source of a price for bookings, profiles
and the assistant): the doctor's own row, else the department's, else the branch's, else the hospital price; a row
applies from `effective_from` up to, not including, `effective_to`. Rows the HIS masters are read only (`read_only`).

Roster rules (`PUT /doctors/{id}/schedule`): overlapping sessions of one doctor → `409 ROSTER_OVERLAP`; sessions at
two branches closer together than the hospital setting `roster.travel_buffer_minutes` (0–240, default 30) →
`409 TRAVEL_BUFFER_TOO_SHORT`; a branch whose slots the HIS masters → `409 MANAGED_BY_HIS`.

Routing settings (E01-S06): `handoff.central_queue_id` (`PATCH /tenant/settings` field `handoff_central_queue_id`, hospital
only, default `null`) names the work queue that takes handoffs from chats with no branch chosen; it must be an active
queue of no branch, else `422 not_a_central_queue`. `emergency.escalation_minutes` (1–60, default 2, a branch may
override it) is how long an unacknowledged alert waits before it is marked escalated and audited as
`emergency_alert.escalated`. Not connected yet: the SMS to a branch's escalation contacts, which needs a staff SMS
sender and a registered DLT template.

### Doctor profiles (Phase 2, E09-S01, E09-S05)

| Route | Permission | Body | Answer | Criteria |
|---|---|---|---|---|
| `GET /doctors/{id}/profile` | `doctors.read` | — | `Profile` with `ETag`; another tenant's or branch's doctor → `404` | E09-S01 |
| `PATCH /doctors/{id}/profile` | `doctors.manage`; `If-Match` | any of `specialty`, `qualifications`, `registration_council`, `registration_number`, `hpr_id`, `languages`, `branch_ids`, `bio` (at most 1500 characters; empty clears it; the same text again is no edit), `bio_ai_assisted` (only `false`: removes the AI-assisted mark) | `Profile`; saved as a draft: a published profile leaves the patient pages until a second person publishes it; a changed bio needs approval again (`bio_status: draft`) | E09-S01-AC1, E09-S05-AC3 |
| `POST /doctors/{id}/profile/publish` | `profile.publish`; `If-Match` | — | `Profile`; someone who edited since the last publish → `403 SEGREGATION_OF_DUTIES`; a banned claim → `422 VALIDATION_ERROR` (code `banned_claim`). Publishing approves the bio: `bio_status: approved`, approver and time stored | E09-S01-AC1, E09-S05-AC3, E09-S06-AC1 |
| `POST /doctors/{id}/registration-check` | `profile.publish`; `If-Match` | `{ public_register }` | `Profile` with `registration_checked: true` | E09-S01-AC3 |
| `PUT /doctors/{id}/branches/{branch_id}/room` | `doctors.manage` within the branch | `{ room }`: 1–20 letters, digits, spaces, `/` or `-`, starting with a letter or digit; `null` clears it | `Profile` with `rooms: [{ branch_id, room }]`; a branch outside the caller's reach, or one the doctor does not work at → `404`. Needs no publish (not on patient pages); audit `doctor.room_set` with the old and new room, none when unchanged. Call next puts the room on a token that has none (D-96) | E13-S03-AC2, E13-S04 |
| `POST /doctors/{id}/profile/bio-drafts` | `doctors.manage`; `Idempotency-Key` | — | `{ en, hi, label: "AI-generated draft" }`: at most 120 words each, from the profile's fields only; nothing is saved but the time it was issued (`doctors.bio_draft_issued_at`, revision 0045); the live bio and its label do not change. A second ungrounded draft → `409 CONFLICT` (reason `bio_draft_ungrounded`: write the bio yourself); AI off → `409 AI_DISABLED`; model failure or time-out → `503` "Draft not available, try again" | E09-S05-AC1, AC2, AC4 |

A changed, non-empty bio saved after a draft was issued is marked AI-assisted in that edit, so the mark is versioned and published by a second person; clearing the bio keeps it, and only `bio_ai_assisted: false` removes it (an audited edit), from the text current then: any later changed bio is marked again, a publish included. `bio_ai_assisted: false` together with a changed bio after a draft is `409` `ai_label_with_new_bio`, and a removal shows in `Profile.bio_ai_unmarked_at` until someone else publishes, so a bio written with AI help is never shown unlabelled
(`bio_ai_assisted` in `Profile`; patient pages show the label with an approved bio). Not yet: the Langfuse trace
check of E09-S05-AC5.

### OPD queue (Phase 2, E13-S01 to E13-S03; plan feature `F13`)

| Route | Permission | Body | Answer | Criteria |
|---|---|---|---|---|
| `POST /appointments/{id}/arrive` | `appointments.arrive` | `{ identifiers_confirmed }` | `201 Token` for a new token, `200` with the same `Token` when the visit already has one; without `identifiers_confirmed: true` → `409 IDENTIFIERS_REQUIRED` and nothing is written; a visit not booked or not today → `409 CONFLICT` (`reason` `not_booked`, `not_today`); outside the caller's branch or department → `404` | E13-S01-AC3, AC4 |
| `POST /queue/tokens` | `appointments.arrive`; `Idempotency-Key` | `{ patient_id, doctor_id, branch_id, identifiers_confirmed }` | `201 Token` for a walk-in; `200` with the patient's open walk-in token for that doctor today; a doctor not active at the branch, or a patient outside the caller's record group → `404` | E13-S01-AC2 |
| `GET /queue?branch_id=&doctor_id=` | `queue.read` | — | `{ items, with_doctor, recall, paused_until }` (a doctor outside the caller's branches → `404`), the lists each `[{ position, token, patient_name, booked_at }]`: today's waiting tokens in call order, the tokens called or in consultation, and the tokens skipped once (the recall list), the last two by call time; `paused_until` is the UTC end of the doctor's running break, or `null` | E13-S01-AC1, AC2, E13-S02-AC3, E13-S03-AC3 |

| `POST /queue/doctors/{doctor_id}/call-next` | `queue.operate`; `Idempotency-Key` | `{ branch_id }` | `Token` now `called`: the first waiting token in call order; a repeat with the same key answers the token the first request called; during a break → `409 QUEUE_PAUSED`; nobody waiting → `409 CONFLICT` (`reason` `queue_empty`); a doctor not active at the branch, or a branch outside the caller's roles → `404` | E13-S02-AC1, AC6 |
| `POST /queue/tokens/{id}/start` | `queue.operate`; an `Idempotency-Key` may be sent and is ignored (a repeated Start changes nothing) | — | `Token` now `in_consultation`. The caller's doctor record decides: a consultant's first Start sets `consultant_started_at` (KPI 22 stop) with `started_by_role: consultant`; a resident's or junior doctor's sets `pre_assessment_at` only; a start from the HIS is kept. A token not called → `409 CONFLICT` (`not_called`); a caller with no doctor record → `403` | E13-S02-AC2, AC4 |
| `POST /queue/tokens/{id}/status` | `queue.operate` | `{ action: skip \| recall \| done \| left }` | `Token`. The first skip puts a called token on the recall list (`skipped`); a second skip, or `left`, marks it `no_show` (left without being seen, a KPI 22 exclusion); `recall` calls a skipped token again; `done` completes a visit in consultation. Repeating an action changes nothing; any other change → `409 CONFLICT` | E13-S02-AC3 |
| `POST /queue/doctors/{doctor_id}/pause` | `queue.operate`; `Idempotency-Key` | `{ branch_id, minutes: 5–480 }` | `{ doctor_id, branch_id, pause_id, paused_until }`: a `doctor_delays` row with reason `break`; Call next is `409 QUEUE_PAUSED` until `paused_until` or a resume; a repeat with the same key answers the first pause; a break already running → `409 CONFLICT` (`reason` `already_paused`); a doctor not active at the branch, or a branch outside the caller's roles → `404`. Audit `queue.pause`. ETAs and patient updates follow with E13-S07 and E13-S05 | E13-S03-AC3, AC5 |
| `POST /queue/doctors/{doctor_id}/resume` | `queue.operate` | `{ branch_id }` | `{ doctor_id, branch_id, pause_id: null, paused_until: null }`: ends a running break now (audit `queue.resume`); a queue that is not paused changes nothing | E13-S03-AC3 |
| `POST /queue/tokens/{id}/priority` | `queue.prioritise` (front desk, branch admin) | `{ reason: elderly \| disability \| pregnancy \| emergency_referral }` | `Token` now `kind: priority` with `priority_reason`: called next, after any token moved up earlier (`prioritised_at`, revision 0053). The same reason again changes nothing; another reason keeps its place. A token not waiting → `409 CONFLICT` (`not_waiting`); without the role → `403`; outside the caller's branches → `404`. Audit `queue.priority_override` with the reason, the earlier kind and the earlier place in the call order | E13-S03-AC1, AC4, AC5 |
| `POST /queue/tokens/{id}/transfer` | `queue.prioritise`; `Idempotency-Key` | `{ doctor_id, room: 1–20 ASCII letters, digits, spaces, `/` or `-` (no dot, so the message shows no link) }` | `Token` in the new doctor's queue: same `label`, `arrived_opd_at` and booking, the next sequence number there, `room` set, still `waiting` (the token's own row moves, D-95). The patient's first reminder holder gets one `queue_update` notice naming the doctor and room; a repeat with the same key answers the first transfer and sends nothing. A token not waiting → `409 CONFLICT` (`not_waiting`); the same doctor → `409` (`same_doctor`); a doctor with no session at the branch today → `409` (`doctor_not_in`); a doctor not active at the branch, another tenant's doctor or token, or a branch outside the caller's roles → `404`; without the role → `403`. Audit `queue.transfer` with both doctors and the room | E13-S03-AC2, AC4, AC5 |

`Token` is `{ token_id, label, kind, status, doctor_id, branch_id, appointment_id, service_date, arrived_opd_at,
version, priority_reason, room }`. `label` is the branch's `queue.token_prefix` (default `OPD`), a hyphen and the branch's count for the
day (`OPD-034`), unique per branch and day. `arrived_opd_at` is UTC and starts the KPI 22 clock. Call order:
priority tokens first, then booked patients by booked time with a walk-in after every `queue.interleave_ratio`
booked patients (branch setting, 1 to 5, default 2), counted across calls. Both settings are in
`PATCH /tenant/settings` and `PATCH /branches/{id}/settings` as `{ queue: { token_prefix, interleave_ratio } }` and
need `F13`. Each new token writes the `queue.check_in` audit row, and the desk writes `queue.call_next`,
`queue.start` and `queue.status`, all with ids only. The HIS consult-start event reaches the queue through
`his_consult_started` on the scheduling contract.

### Waiting-hall screens (Phase 2, E13-S04; plan feature `F13`)

| Route | Who | Body | Answer | Criteria |
|---|---|---|---|---|
| `POST /display-devices` | `queue.displays.manage` within the branch; `Idempotency-Key` | `{ branch_id, name, rooms }`; `rooms` up to 100, each as the doctor room rule; empty shows the whole branch | `201 Screen` with `status: pairing` and `display_path` (`/queue/display/{id}`); audit `display.create` | E13-S04-AC1 |
| `GET /display-devices?branch_id=` | `queue.displays.manage` | — | `{ items: [Screen] }`; a branch outside the caller's reach → `404` | E13-S04 |
| `POST /display-devices/{id}/pair` | `queue.displays.manage` | `{ code }`: the 6 digits the TV shows | `Screen` now `active`; a wrong, used or expired code → `422 VALIDATION_ERROR`; audit `display.pair` | E13-S04-AC1 |
| `DELETE /display-devices/{id}` | `queue.displays.manage` | — | `204`; the TV's feed and stream refuse it within seconds; audit `display.revoke` | E13-S04-AC4 |
| `POST /display-devices/{id}/pairing-codes` | the TV, no session; 10 a minute per address | — | `201 { code, expires_at }`: a new 6-digit code for 10 minutes, replacing any earlier one, and a new device token in the `display_device` cookie (httpOnly, `SameSite=Strict`, path `/api/v1/queue/display`, `Secure` in production; only hashes are stored). A paired, revoked or unknown screen → `404` | E13-S04-AC1 |
| `GET /queue/display` | the device cookie; 120 a minute per address | — | `{ name, rooms, called: [{ label, room, status, called_at }], server_time }`: the latest 30 tokens called or with the doctor today in the screen's rooms. No name, phone, UHID or department, and nothing whose department, or whose doctor's department at the branch, is marked sensitive; a token whose department cannot be told shows only while the branch marks no department sensitive (D-97). An unknown, unpaired or revoked device → `401 UNAUTHENTICATED`, one message for all three | E13-S04-AC2, AC4 |
| `GET /queue/display/events` | the device cookie | — | SSE: `event: feed` with the same body when it changes (checked every 2 s), `event: alive` every 15 s, `event: unpaired` and the end of the stream when the device is refused; the stream ends after 5 minutes and the browser reconnects | E13-S04-AC2, AC3, AC4 |

`Screen` is `{ id, branch_id, name, rooms, status: pairing | active | revoked, paired_at, last_seen_at, display_path, version }`;
`last_seen_at` is written at most once a minute. The TV finds its hospital from the screen through the definer
lookups of revision 0057, not from a session. Known limits: a hospital on its own database cluster cannot pair a
screen yet (the lookup reads the shared cluster); the feed has no wait estimate; several TVs behind one address
share its read limit (the TV polls every 5 s only when the stream is down).

### One patient record across a chain's branches (Phase 2, E01-S07)

| Method & path | Permission | Request | Response | Source |
|---|---|---|---|---|
| `POST /persons/search` | `patients.search` for the whole hospital | `{ mobile, branch_id? }`; the number only in the body | `{ families, unlinked, records_not_shared }`. With `branch_id`, only that branch's record group is searched; when the number has a record only in another group, `families` and `unlinked` are empty and `records_not_shared` is `true` (the screen's "Records not shared" notice). A branch of another tenant or an unknown one → `404` | E01-S07-AC2, AC5 |
| `GET /persons/{person_id}?before=` | `patients.read` | `before`: the `next_before` of the newer page, a day `YYYY-MM-DD` (a time is refused with `422`) | `{ person_id, full_name, date_of_birth, sex, phone_last4, preferred_locale, appointments: [{ branch_id, branch_name, date, department_name, full, appointment_id, ref, start_time, status, doctor_name, consult_mode }], next_before }`, newest first, about 50 a page; a page ends at a whole day of the hospital's calendar and `next_before` is that day, so paging never reveals the time of a minimised row. At a branch or department the caller's `appointments.read` does not reach, `full` is `false` and only branch, date and department are set; each such branch shown writes audit `patient.cross_branch_viewed` (viewer, branch, patient). Hospital-wide roles such as the call centre see every row in full | E01-S07-AC3, AC4 |

Family at the front desk (E06-S09). `POST /persons/search` finds a number by equality on its blind index: the
number travels in the body only and is never in SQL text, a URL or a log; every search writes audit
`patients.searched` with the holder and person ids it returned, never the number.

| Method & path | Permission | Request | Response |
|---|---|---|---|
| `GET /account-holders/{holder_id}/persons?locale=` | `patients.search` | | the holder's family as in `GET /family` of the patient API; audited `family.viewed`; another tenant's holder `404` |
| `POST /account-holders/{holder_id}/consent-codes` | `patients.write` | | `201 { challenge_id, expires_in_seconds, channel, destination_last4 }`: a code to the holder's own number for consent at the counter; `503 PROVIDER_UNAVAILABLE` when neither WhatsApp nor SMS sends it |
| `POST /account-holders/{holder_id}/persons` | `patients.write`; `Idempotency-Key` | the member fields of `POST /family`, plus `consent_method`: `verbal` with `verbal_consent_recorded: true` (the holder agreed aloud; the staff member is recorded as the witness), or `otp` with `challenge_id` and `code` | `201 Member`; the same refusals as `POST /family`, plus `400 OTP_INVALID` for a wrong code (the attempt counts) and `OTP_EXPIRED` for a code sent to another number. The consent record stores the method as its evidence: `verbal:<request id>` or `otp:<challenge id>` |

Children's consent report for the data protection officer (E06-S07-AC4):

| Route | Permission | Answer |
|---|---|---|
| `GET /compliance/consents/report?segment=children` | `privacy.manage` (DPO only) | `{ segment, rows: [{ purpose, branch_id, branch_name, given, withdrawn }] }`: the current consent per person and purpose (its newest row), for persons under 18 in the hospital's time zone, counted per purpose and branch in SQL. A person's branch is the branch of their latest appointment; a person with none counts with `branch_id: null`. No name, phone or person id. Other staff get `403` |

Family settings of the hospital (E06-S10), kept in the hospital settings document under `family`:

| Method & path | Permission | Request | Response |
|---|---|---|---|
| `GET /tenant/settings/family` | `settings.read` | | `{ relationships: [{ code, offered, label_en, label_hi }], max_members, accounts_over_limit }` with an `ETag` |
| `PATCH /tenant/settings/family` | `settings.write`; `If-Match` | any of `{ relationships: [{ code, offered, label_en?, label_hi? }], max_members }` | the settings with a new `ETag`; `422` per field: `max_members` outside 1 to 6 (`out_of_range`: ABDM allows six ABHA numbers per mobile number), `unknown_code` (codes cannot be added or renamed), `duplicate`, `label_needs_both_languages` (a label is English and Hindi, up to 40 characters each), `none_offered`. `412` on a stale version. Lowering the limit removes nobody: `accounts_over_limit` counts the numbers above it, which can add no one until they are under it. Audited `settings.family.updated` with before and after |

Corrections and date-of-birth reviews (E06-S08), each person scoped by the caller's record-group reach (`404`
outside it):

| Method & path | Permission | Request | Response |
|---|---|---|---|
| `PATCH /persons/{person_id}` | `patients.identity.decide` (Registration desk, Front-desk executive) | `If-Match` from `GET /persons/{person_id}`; any of `{ full_name, date_of_birth, sex }` | the person with a new `ETag`; `412` on a stale version. A new date of birth closes waiting requests for it as rejected |
| `DELETE /family-links/{link_id}` | `patients.family.manage` (Registration desk, branch admin) | | `204`; `409 CONFLICT` `visit_ahead` naming the visit, as in the patient API |
| `GET /patient-change-requests?status=pending&cursor=` | `patients.identity.decide` | | `{ items: [{ change_request_id, person_id, person_name, field, old_value, current_value, requested_value, holder_phone_last4, requested_at, status }], next_cursor, etags }`, oldest first; only requests whose requester is still linked |
| `POST /patient-change-requests/{id}/approve` | `patients.identity.decide` | `If-Match`: `etags[id]` | the request (`approved`) with a new `ETag`; the stored date changes now and `person.updated` is emitted. `412` stale; `409` `already_decided`, `link_ended` (the requester was unlinked) or `record_changed` (`current_value` is no longer `old_value`: reject it) |
| `POST /patient-change-requests/{id}/reject` | `patients.identity.decide` | `If-Match`; `{ reason }` (1 to 300) | the request (`rejected`); nothing changes on the person |
| `GET /profile-claims?status=waiting&cursor=` | `patients.identity.decide` | | `{ items: [{ claim_id, kind, status, person_id, person_name, claimant_last4, disputed_by_last4, created_at, completes_at, disputed_at, hold_reason }], next_cursor, etags }`, oldest first: claims a caregiver disputed (`kind: "dispute"`), claims held for the desk (`kind: "held"`, `hold_reason` `caregivers_not_told`, `earlier_dispute` or `contested`; D-94) and claims refused after three mismatches and not yet reviewed (`kind: "refused"`, no person), only in the caller's record groups (E06-S06, D-92) |
| `POST /profile-claims/{id}/uphold` | `patients.identity.decide` | `If-Match`: `etags[id]` | a disputed or held claim completes now, as at the end of its window (`status: "completed"`), or is `cancelled` if the person, the number or its record group changed meanwhile. `412` stale; `409` `already_decided` |
| `POST /profile-claims/{id}/reject` | `patients.identity.decide` | `If-Match`; `{ reason }` (1 to 300) | a disputed or held claim ends `rejected` and the family keeps everything; a refused claim is marked reviewed with the note. Audited `family.profile_claim_decided` |

The account holder who asked is told the decision as a `family_update` notice (template variables `person_name`,
`decision`: `approved` or `rejected`), queued in the decision's transaction, once per request. A hospital without an
approved template for it still decides; the notice is recorded as skipped.

Record groups: one phone number is one record within a tenant and a record group
(`ux_account_holders_tenant_phone`). The hospital setting `share_patient_record_across_branches` (default `false`)
decides the group of a branch: off, each legal entity (`branches.legal_entity_code`) is its own group; on, the whole
tenant is one group (`record_group_for(branch_id)`, revision 0034). A person first registered by booking them takes the group of the branch whose roster has the slot; a family member takes the holder's group. Holders who sign in on the patient app, and Phase 1 Telegram registrations, have no branch and take `default`, the group of the hospital's primary legal entity (its branches keep `legal_entity_code` `default`). Changing it needs `settings.write` and
`organisation.manage` for the whole hospital (a branch admin cannot) and plan feature `F1.chain`. Not verified: the
legal basis for one record across separately incorporated branches; the chain's DPO and counsel confirm it before
the setting is turned on.

### AI assistant and knowledge (Phase 2, P6, E10)

Every route needs a staff session; the permission is checked at the route and again in the service for the whole
hospital. A missing permission is `403`; a record outside the caller's reach is `404`.

| Method & path | Permission | Request | Response |
|---|---|---|---|
| `GET /assistant/settings` | `assistant.settings.manage` | | `{ enabled, languages, handoff_hours: { time_zone, days, start, end }, emergency_number, emergency_phrase_count, version }` with an `ETag` |
| `PATCH /assistant/settings` | `assistant.settings.manage`; `If-Match` | any of `{ enabled, languages (1 to 8), handoff_hours }` | the settings with a new `ETag`; `412` on a stale version |
| `GET /assistant/kill-switch` | `assistant.settings.manage` | | `{ ai_enabled }` |
| `POST /assistant/kill-switch` | `assistant.settings.manage`; a sign-in or re-authentication within the step-up window | `{ ai_enabled, reason }`; `reason` (up to 500 characters) is required to switch off | `{ ai_enabled }`; `422` `/reason` `required` or `too_long`; a stale sign-in is refused as a step-up. Audited `ai.kill_switch_changed` with before and after and the reason's length only; the tenant's gate is dropped at once, so the next turn sees it (P6-S08-AC1, AC4) |
| `GET /assistant/usage?from=&to=` | `assistant.usage.read` | days `YYYY-MM-DD`; default the last 30 days, at most 92 | `{ start, end, rows: [{ day, channel, purpose, calls, tokens_in, tokens_out, conversations, cost_paise }], priced: false }`; `422` `/to` `out_of_range`. Read through row-level security alone: only the caller's tenant. Rows hold counts, never prompt or reply text. `purpose` is `chat`, `draft`, `translation` or `embedding`; for `embedding` on the Gemini Developer API `tokens_in` counts characters (the API reports no tokens). Prices arrive with the rate cards (E05-S07); until then `cost_paise` is 0 (P6-S07-AC4) |
| `POST /conversations/{conversation_id}/reply-drafts` | `conversations.reply` | | `201 { id, text, status }`; with AI off, over the limit or no model available the screen keeps the manual reply. Audited `assistant.draft_suggested` with the model and prompt version |
| `GET /knowledge/documents` | `knowledge.read` | | `[{ id, doc_code, title, category, audience, branch_id, department_id, status, version, review_due_date, updated_at, can_retire }]`, the caller's reach only, by code, at most 500 |
| `POST /knowledge/documents/{document_id}/retire` | `knowledge.publish` at the document's branch and department; `If-Match` | | the document (`archived`) with a new `ETag`; its passages leave retrieval in the same transaction. Retiring an archived document changes nothing. `412` stale, `404` outside reach. Audited `document.retired` |

What keeps working with AI off, over the daily limit, or with no model available: patients get the menu text and a
Talk to staff button (with no model available, also the hospital's phone number); emergencies are still detected
and alerted without a model; staff reply by hand, and every AI screen says AI is not available. Limits: at most 3
turns per conversation on the larger model, a daily token allowance per tenant, and the kill switch per tenant.
The 80% allowance notice waits for the plan allowance of E05 (P6-S08-T02).

### Privacy settings (Phase 2, E02-S01)

Notice wording and retention belong to the data protection officer, contacts to the DPO and the chain admin; every
staff member may read the contacts. Each change is audited (the audit row keeps hashes of the before and after
images only) and mailed to the DPO and the chain admins.

| Method and path | Permission | Notes |
|---|---|---|
| `GET /consent-notices` | `consent_notices.manage` | Every version per kind and language, newest first |
| `POST /consent-notices` | `consent_notices.manage` | `{kind, locale: en\|hi, body_text}`; a draft with the next version number; `Idempotency-Key` |
| `POST /consent-notices/{id}/publish` | `consent_notices.manage` | Sign-in within 5 minutes (`STEP_UP_REQUIRED`); retires the published version of that kind and language; new consents use the new one, earlier consents keep theirs; `409` if it is not a draft |
| `GET /retention-policies` | `retention.manage` | Each category with its class, floor, default and period; `ETag` |
| `PUT /retention-policies` | `retention.manage` | `{policies: [{data_category, period_days, action}]}`, `If-Match`, sign-in within 5 minutes; below the floor `422 RETENTION_BELOW_MINIMUM` with `data_category` and `minimum_days` (audit and security logs: 365); a changed rule goes back to `draft` until a dry run and the DPO enable it |
| `GET /privacy-contacts` | any staff | DPO, grievance officer and breach contact; `ETag` |
| `PUT /privacy-contacts` | `privacy_contacts.manage` | `{dpo?, grievance_officer?, breach_contact?}` each `{name, email, phone?, is_public}`, `If-Match`; sign-in within 5 minutes (`STEP_UP_REQUIRED`); only the roles given change and none can be cleared; the change notice also goes to the DPO address it replaces |

Go-live needs a DPO and a breach contact: until both are saved, `Compliance.checklist_items` reports the item
`privacy_contacts` as blocked with "Privacy contacts missing".

### Retention runs and legal holds (Phase 2, E02-S05)

A rule runs only after a dry run of its current period (within 7 days) and the DPO enabling it. The nightly job
`retention.apply` (02:50 tenant-local, maintenance role) purges message bodies and call transcripts in place and deletes
redaction counts, in batches of 5,000; it never touches a record an active legal hold covers, and audit and security
logs keep 365 days whatever the period. Audit rows, call recordings, prescriptions and reports are counted by the
dry run but cannot be enabled yet (`409 RETENTION_NOT_APPLIED`): audit rows wait for the chain's anchor
(E02-S09-T03), recordings and clinical records for the deletion of every S3 object version.

| Method and path | Permission | Notes |
|---|---|---|
| `POST /retention-policies/dry-run` | `retention.manage` | Per saved rule: `due` (past the period, not held), `oldest`, `held: [{hold_id, records}]`, `applied`; deletes nothing; draft rules become `dry_run_done`; the new collection `ETag` |
| `POST /retention-policies/{category}/enable` | `retention.manage` | `If-Match` (the collection), sign-in within 5 minutes; `409 RETENTION_DRY_RUN_REQUIRED` without a dry run of the current period in the last 7 days; `409 RETENTION_NOT_APPLIED`; returns the policies with their `ETag` |
| `POST /retention-policies/{category}/disable` | `retention.manage` | As enable; the rule stops at the next night |
| `GET /retention-runs` | `retention.manage` | The last 20 dry runs and nightly runs: per category `due` or `affected` and `held` per hold id; `more_remaining` when the next night goes on from the run's cursor |
| `GET /legal-holds` | `retention.manage` | `status=active\|released\|all` (default `active`), newest first, at most 200 |
| `POST /legal-holds` | `retention.manage` | `{scope: patient\|insurance_case\|complaint, target_id, reason}`; `Idempotency-Key`; sign-in within 5 minutes; another hospital's record is `404`; covers the patient, the case's or complaint's patient and account holder, and every account holder linked to the patient |
| `DELETE /legal-holds/{id}` | `retention.manage` | `{reason}`, `If-Match`, sign-in within 5 minutes; the hold stays as `released` with the reason; `409` if already released |

Reasons are personal text: they reach audit rows only as hashes. Run audit rows (`retention.run`) carry counts only.

### Data rights requests (Phase 2, E02-S04)

Requests to see, correct or erase personal data, a grievance, a nominee or a consent withdrawal. DPDP Rules r.14(3)
sets the ceiling: every request is answered within 90 days of arrival (`due_at`). The hospital's own target is 30 days
(`target_at`). The DPO is reminded at 20 days, and the chain admins are alerted at 60 and 80 days (the
`rights_deadline` timer).

| Method and path | Permission | Notes |
|---|---|---|
| `POST /rights-requests` | `rights_requests.create` | `{kind, channel: desk\|email\|phone\|post, person_id?, received_at?}`; `received_at` may be earlier than now, never later; `Idempotency-Key`; the request waits as `awaiting_verification` |
| `GET /rights-requests` | `rights_requests.manage` | Soonest due first; `open_only`, `page`, `page_size`; carries `server_time`, so the console counts deadlines on the server's clock |
| `GET /rights-requests/{id}` | `rights_requests.manage` | With its history; `account_holder_id` is the requester; while none is set, `linked_holders` lists the person's family accounts linked when the request was logged; `ETag` |
| `POST /rights-requests/{id}/verify-identity` | `rights_requests.manage` | `{account_holder_id?}`, `If-Match`. Accepted only after the requester signed in to the patient app with a one-time code since the request was logged. The requester is the request's own holder, or else the person's only linked holder, or else the one named. `409` `not_signed_in`, `holder_not_named` (several linked, none named), `other_holder`, `no_linked_holder`, `link_ended`, `not_the_data_principal` (an erasure or access request whose holder is neither the person's own account nor a guardian of a person under 18, D-99); `422` `not_linked` |
| `POST /rights-requests/{id}/decide` | `rights_requests.manage` | `{decision: approved\|rejected, reason?, correction?: {person_version, full_name?, date_of_birth?}}`, `If-Match`, sign-in within 5 minutes (`STEP_UP_REQUIRED`). A rejection needs a reason and a saved DPO contact (`409 dpo_contact_missing`). Any correction decision needs a reason. `409` `not_verified`, `already_decided`, `link_ended` (on an approval), `not_the_data_principal` (on an erasure or access approval, D-99), `no_subject` (an erasure naming no person or account) |

States: `awaiting_verification`, then `verified`, then the decision:

- `rejected`: the reason goes to the holder with the DPO's contact and the Data Protection Board of India.
- an approved access request: `in_progress` until its export is delivered.
- an approved erasure: `approved`, then `in_progress` while the erasure runs store by store with the database
  last (data LLD 5.3); a person under a legal hold waits until it is released. When it starts, the account
  is blocked (no sign-in, booking, notice or chat) and its sessions end. When every store is final, the
  request becomes `completed` with `completed_at`, and the erasure certificate (a PDF naming no one, its
  SHA-256 in `erasure_jobs`) is stored as a document of kind `erasure_certificate` (E02-S06-T04). No API
  serves the certificate yet.
- other approved kinds: `completed`.

An approved correction is made through the desk's person correction. The reason text never enters audit rows or
events.

### Payments (Phase 2, E19; plan feature `F19`)

Amounts are integer paise. Every route names its permission and the service checks it again with the caller's
branch reach, so another branch's or tenant's record is `404`. Writes that start something take
`Idempotency-Key`; writes to a versioned record take `If-Match` (`412` on a stale version, `428` without it).
Gateway tokens and webhook secrets never leave the server.

| Method and path | Permission | Notes |
|---|---|---|
| `GET /payment-gateways` | `payments.gateways.manage` | Connected accounts with status and merchant name; no token |
| `POST /payment-gateways/razorpay/connect` | `payments.gateways.manage` | Sign-in within 5 minutes; `{authorize_url}` |
| `GET /payment-gateways/razorpay/callback` | `payments.gateways.manage` | The gateway's browser redirect: back to `/settings/payments` with `connected`, `failed` or `try_again`; never a problem |
| `POST /payment-gateways/{id}/disconnect` | `payments.gateways.manage` | `If-Match`, sign-in within 5 minutes |
| `GET /payment-rules`, `PUT /payment-rules` | `payments.rules.read`, `payments.rules.manage` | Hold 15-30 minutes, refund tiers, fallback, counter QR expiry, pay-to-confirm per branch department; `If-Match` on PUT; pay-to-confirm on an emergency department is `422 EMERGENCY_NOT_GATED` |
| `POST /payment-intents` | `payments.collect` | `{appointment_id}`, `Idempotency-Key`; see below |
| `GET /payment-intents`, `GET /payment-intents/{id}` | `payments.read` | `status` `open`, `paid`, `closed` or `all`, cursor pages; the detail has its payments and refunds and an `ETag` |
| `GET /payment-intents/{id}/events` | `payments.read` | Server-sent events: `payment.status_changed` with `{intent_id, version}` when the request changes, a ping every 15 s, closed after 5 minutes; 404 before the stream for another branch's request. The counter screen polls every 5 s when the stream is down |
| `POST /payment-intents/{id}/links` | `payments.collect` | Send the link again; `Idempotency-Key` |
| `POST /payment-intents/{id}/cancel` | `payments.collect` | Ends an open request and cancels its link at the gateway |
| `POST /counter-qr` | `payments.counter` | Single-use UPI QR for the visit's fee; `Idempotency-Key` |
| `POST /payment-intents/{id}/external` | `payments.counter` | Cash or card taken on the HIS, with its receipt number |
| `GET /payments/{id}/refund-quote` | `refunds.request` | What the hospital's refund rule allows for this payment now |
| `GET /refund-requests` | `refunds.read` | Refunds by status, cursor pages |
| `POST /refund-requests` | `refunds.request` | `{payment_id, reason_code, amount_paise?}`, `Idempotency-Key`; never to another account; over the capture `422 REFUND_EXCEEDS_CAPTURED` |
| `POST /refund-requests/{id}/approve`, `.../reject` | `refunds.approve` | `If-Match`; not by the requester; approve needs sign-in within 5 minutes |
| `GET /reconciliation/runs` | `reconciliation.manage` | Daily runs per gateway account: `completed`, `failed` (retrying hourly), `not_reconciled`; counts per category and open gaps |
| `GET /reconciliation/runs/{id}/items` | `reconciliation.manage` | `status` `open`, `resolved` or `all`, optional `category`, cursor pages; each item has expected and gateway paise and `aged` (open over 2 working days) |
| `GET /reconciliation/runs/{id}/items.csv` | `reconciliation.manage` | Every item of the run in INR; a formula-like cell is prefixed with `'` |
| `POST /reconciliation/items/{id}/resolve` | `reconciliation.manage` | `{owner_staff_user_id, note}` (1-2000 visible characters), `If-Match`; audit `recon.resolve` with actor, owner and note |

`POST /payment-intents` (E19-S02-AC1, AC2, AC6): the amount is the appointment's fee from the fee master, never
a field of the request. A pay-to-confirm appointment (`pending_payment`) gets an intent of purpose
`opd_pay_to_confirm` expiring with its hold. Answer `201 {intent, replayed}`; the same `Idempotency-Key` returns
the same intent and link (`Idempotent-Replayed: true`), and the same key for another request is
`409 IDEMPOTENCY_CONFLICT`. A visit without a fee is `422 VALIDATION_ERROR` (`nothing_to_pay`); one that is not
waiting for a payment is `409 CONFLICT` (`not_payable`); no connected account is `409 GATEWAY_NOT_CONNECTED`.
Enabling pay-to-confirm for an emergency department through `PUT /payment-rules` is `422 EMERGENCY_NOT_GATED`.
The intent is committed before the gateway is called; the link is made after, with up to 3 attempts on the same
reference. Only a verified capture marks it paid.

### Estimates and cashless insurance (Phase 2, E20; plan feature `F20`)

Every route checks its permission with the caller's branch reach: another branch's or tenant's case is `404`.
Payer and case writes that create something take `Idempotency-Key`; payer and validity updates take `If-Match`.
Policy and member numbers are stored encrypted and shown as their last 4 characters only.

| Method and path | Permission | Notes |
|---|---|---|
| `GET /payers` | `payers.read` | Every payer with its non-payable items, checklist, desk contact and `version` |
| `POST /payers` | `payers.manage` | `{code, name, kind, status?, desk_contact?, non_payables?, checklist?}`, `Idempotency-Key`; a used code is `409` |
| `PATCH /payers/{id}` | `payers.manage` | Any of the fields but `code`, `If-Match`; the lists apply to estimates and cases created after the save |
| `GET /insurance-settings`, `PUT /insurance-settings` | `payers.read`, `payers.manage` | `{validity_days}` 1-90 (default 7), `If-Match` on PUT |
| `GET /insurance-cases` | `insurance.manage` | `status` `open` or `all`, cursor pages; each case has its status and the pre-authorisation and final-approval clocks |
| `POST /insurance-cases` | `insurance.manage` | `{patient_id, branch_id, payer_id, admission_ref?, policy_number?, member_id?, is_emergency?}`, `Idempotency-Key`; the patient must be live and in the branch's record group, otherwise `422` with `/patient_id` `not_found` whatever the reason; copies the payer's checklist |
| `GET /insurance-cases/{id}` | `insurance.manage` | The case, its copied checklist and every step with server time, actor and source |
| `POST /insurance-cases/{id}/events` | `insurance.manage` | `{event, outcome?, note?, corrects_event_id?, reason?}`, `Idempotency-Key`; the time is the server clock's, never the request's; a mistake is a `correction` with a reason that voids the step it names |
| `GET /insurance-cases/{id}/timeline.pdf` | `insurance.manage` | The timeline with UTC and hospital-local times; audited as `insurance.timeline_export` |

IRDAI clocks (E20-S06): `preauth_submitted` starts a 1-hour clock that the next `preauth_decided` stops;
`final_auth_requested` starts a 3-hour clock that `final_approved` stops. A second request while one waits is
`409`. When a clock runs out, the worker emails the insurance desk and finance managers of the branch (case number
and branch only) and audits `insurance.irdai_alert`.

### Document settings (Phase 2, E15-S11; plan feature `F15`)

Without `F15` every route below, and a branch settings save that names a document setting, is `403`
`FEATURE_NOT_IN_PLAN`. A row with a `branch_id` needs the permission at that branch; a row without one is the
hospital's and needs it for the whole hospital; another branch's or tenant's row is `404`. Every change is audited
as `documents.settings_update` with before and after (hashes). Changes apply to documents rendered after the save.

| Method and path | Permission | Notes |
|---|---|---|
| `PATCH /branches/{id}/settings` | `settings.write` | `care: {signature_tier, delivery_mode}` (`image_signature`, `dsc`, `esign`; `otp_link`, `pdf`; null resets to the hospital's) and `alerts_on_call_doctor_staff_user_id` (an active staff account linked to a doctor, else `422` `not_a_doctor_account`; with `F17` alone it may still be set). `PATCH /tenant/settings` takes `care` for the whole hospital |
| `GET /result-hold-rules?branch_id=` | `settings.read` or `reports.hold` | Active rules of the caller's branches plus the hospital's; with `branch_id`, that branch's and the hospital's |
| `POST /result-hold-rules` | `settings.write` | `{branch_id?, match_kind: test_code or category, match_value, notify_role_id?}`, `Idempotency-Key`; an active duplicate is `409`; a removed one comes back |
| `DELETE /result-hold-rules/{id}` | `settings.write` | `204`; marks the rule inactive; a repeat changes nothing |
| `GET /partner-pharmacies` | `settings.read` | The hospital's partners (never pharmacies a patient typed), active and inactive, with `version` |
| `POST /partner-pharmacies` | `settings.write` | `{name, branch_id?, delivery_channel: whatsapp or email, delivery_address, whatsapp_opt_in_at?, whatsapp_opt_in_evidence?}`, `Idempotency-Key`; WhatsApp numbers in E.164 (`+91...`); an opt-in needs the WhatsApp channel and its evidence |
| `PATCH /partner-pharmacies/{id}` | `settings.write` | Any field, `If-Match`; channel and address change together; `whatsapp_opt_in_at: null` withdraws the opt-in; `status: inactive` deactivates (never deleted) |
| `POST /branches/{id}/letterhead-uploads` | `settings.write` | Not served yet: waits for the malware scanner (PNG under 1 MB, else `413`; other types `415`) |

`GET /auth/me` also returns `features`: each plan switch as `on`, `not_in_plan`, or `off_by_admin` when the plan includes
it but the hospital's admin turned it off for every branch (P2-S07-AC2).

Every write adds an audit row with `actor_type = "staff"` and the staff user id, in the same transaction as the change (GAP-18).

Known gaps in the implementation (not verified by a test, found by reading the code):
