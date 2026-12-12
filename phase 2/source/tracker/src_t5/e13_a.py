"""E13 Smart OPD queue and live wait time: stories S01-S05 (release R2).

Task order and keys are frozen (ids are published); new tasks go at the end of a story.
"""

from common import A11Y, BE_TESTS, ISO, RLS, STAFF_LANG, WEB_E2E, Story


def s01() -> Story:
    s = Story("E13-S01")
    s.t("db", "DB", "db", 6,
        "Create `queue_tokens` and append-only `queue_events` in tenant-branch revision 0017",
        "Add `queue_tokens` and `queue_events` exactly as data LLD 3.6 specifies (`ux_queue_tokens_appointment` "
        "makes a second check-in for the same appointment impossible; `ux_queue_tokens_label` keeps labels unique "
        "per branch and day) in `apps/backend/migrations/versions/0017_*.py`, with " + RLS + "; `queue_events` also "
        "gets the T5 append-only trigger. Token sequence numbers come from `tenant_counters` (one counter per "
        "branch, doctor and session date). Downgrade drops both tables while empty (section 4.6). E08-S04-T01 adds "
        "`scan_share_tokens.queue_token_id` against this table. "
        "Done when: E13-S01-AC1, AC3 and AC5 have their storage, `test_migrations.py` proves upgrade and downgrade, "
        "and the catalog test lists both tables.",
        [1, 3, 5], ["P2-S04-T05"])
    s.t("be-order", "BE", "be", 6,
        "Write the queue ordering policy with the tenant interleave ratio",
        "Pure function in `apps/backend/src/clinic/scheduling/domain/queue.py`: arrived booked patients are ordered "
        "by scheduled start, walk-ins by arrival, and walk-ins are interleaved so that at most N arrived booked "
        "patients stand between consecutive walk-ins (N from the branch setting `queue.interleave_ratio`, default "
        "2:1 until E13-S09 sets it). No I/O and no clock reads, so it is reused by call next (E13-S02), transfer "
        "(E13-S03) and the ETA (E13-S07). "
        "Done when: unit tests in `" + BE_TESTS + "/unit/test_queue_order.py` prove E13-S01-AC1 and AC2 orderings, "
        "including ties and an empty queue.",
        [1, 2])
    s.t("be", "BE", "be", 8,
        "Issue OPD tokens from the two-identifier arrive call and the walk-in token call",
        "Add `Queue.check_in` in `apps/backend/src/clinic/scheduling/app/queue.py`. Extend "
        "`POST /api/v1/appointments/{appointment_id}/arrive`, which E07-S01-T02 serves with the two-identifier gate, "
        "so that where F13 is on it issues the OPD token, and add `POST /api/v1/queue/tokens` for walk-ins (LLD "
        "api-scheduling) with the same gate. Without the confirmation both return 409 `IDENTIFIERS_REQUIRED` and "
        "write no token or arrival time. Store `arrived_opd_at` in UTC, the label (for example `OPD12-034`) and the "
        "sequence; a repeat for the same appointment returns 200 with the existing token. Write `queue_events` "
        "`arrived`, emit `queue.token_issued` through the outbox and audit `queue.check_in` (actor, tenant, branch, "
        "token ID, request ID, before/after hash; no name or phone). Other tenants and out-of-scope branches get 404. "
        "Done when: E13-S01-AC1 to AC6 pass in `" + BE_TESTS + "/integration/scheduling/test_queue_checkin.py` "
        "against Postgres with RLS on.",
        [1, 2, 3, 4, 5, 6], ["db", "be-order", "E07-S01-T02", "P2-S02-T04", "P3-S05-T02", "P4-S01-T02"])
    s.t("be-scan", "BE", "be", 3,
        "Expose idempotent check-in on the scheduling contract for Scan & Share arrivals",
        "Publish `Queue.check_in(visit, source)` in `scheduling/contracts.py` with source `scan_share`, keyed by the "
        "appointment (or the walk-in visit), so the Scan & Share handler of E08-S04-T03 gets the existing token back "
        "unchanged when the patient is already checked in, and no second token or arrival time is written. This task "
        "does not depend on E08-S04: E08-S04-T03 calls this contract, which keeps the cross-part graph acyclic. "
        "Done when: E13-S01-AC3 passes for source `scan_share` at the contract level in `test_queue_checkin.py`.",
        [3], ["be"])
    s.t("fe", "FE", "fe", 3,
        "Add the token to the arrive call and the walk-in token call in the staff data layer",
        "Extend the arrive mutation that E07-S01-T04 adds to `apps/web/features/today/use-day-actions.ts` with the "
        "token in the response, add the walk-in token call with an `Idempotency-Key`, zod schemas for the token, and "
        "refetch the queue on the SSE notice `queue.changed` (LLD 8.6); the `IDENTIFIERS_REQUIRED` message mapping "
        "comes from E07-S01-T04. "
        "Done when: Vitest covers the token schema and the repeat-check-in response of E13-S01-AC3 and AC4.",
        [3, 4], ["be", "E07-S01-T04"])
    s.t("ui", "FE", "ui", 8,
        "Build the check-in panel on the `/queue` screen for a 1024 px tablet",
        "Add `apps/web/app/(staff)/queue/page.tsx` and `apps/web/features/queue/check-in-panel.tsx`: find the "
        "booked patient or register a walk-in, use the `Two identifiers confirmed` action from E07-S01-T05, then "
        "Check in; show the token label and the patient's place in the doctor's sequence; " + STAFF_LANG + "; "
        "keyboard-first flow, 4.5:1 contrast, using the slotsense-design skill. "
        "Done when: the CI part of E13-S01-AC7 passes (Playwright and axe) and AC1, AC2 and AC4 are visible in the flow.",
        [1, 2, 4, 7], ["fe", "E07-S01-T05"])
    s.t("sec", "SEC", "sec", 2,
        "Review check-in for tenant isolation, two identifiers and audit content",
        "Review the check-in endpoints and the contract: verifies CTL-12 (two identifiers before a token), CTL-15 and "
        "CTL-16 (404 for tenant B and other branches, RLS on both tables), CTL-17 (no tenant context, no query) and "
        "CTL-57 (audit `queue.check_in` without name or phone). "
        "Done when: findings are fixed or logged against the task and E13-S01-AC4 to AC6 are confirmed.",
        [4, 5, 6], ["be"])
    s.t("doc", "DOC", "be", 1,
        "Document the walk-in token endpoint and the token on the arrive response",
        "Update `docs/api/staff-api.md` and the FastAPI route descriptions for `POST /api/v1/queue/tokens`, the "
        "token fields on the arrive response and the idempotent repeat; `IDENTIFIERS_REQUIRED` and the arrive call "
        "itself are documented by E07-S01-T07. "
        "Done when: the OpenAPI document and the staff API guide describe E13-S01-AC3 and AC4 behaviour.",
        [3, 4], ["be", "E07-S01-T07"])
    s.qa(8, "Automate every E13-S01 criterion",
         "Integration tests in `" + BE_TESTS + "/integration/scheduling/test_queue_checkin.py` (AC1 order and UTC "
         "arrival, AC2 interleave, AC3 repeat at the desk and through the contract with source `scan_share` (the "
         "ABDM end-to-end path is tested by E08-S04-T08), AC4 409 and nothing written, AC6 audit fields), " + ISO +
         " (AC5), and `" + WEB_E2E + "/queue-checkin.spec.ts` for the tablet flow with a " + A11Y + " (AC7). "
         "Done when: all seven criteria pass in CI with RLS on and the manual screen-reader pass is recorded.",
         ["ui", "be-scan", "sec"])
    return s


def s02() -> Story:
    s = Story("E13-S02")
    s.t("db", "DB", "db", 3,
        "Add the starter's roster role to tokens and the consultant role to doctors",
        "Add `queue_tokens.started_by_role` and `doctors.roster_role` (consultant, resident, junior_doctor; default "
        "consultant) as data LLD 3.4 and 3.6 now specify, in an expand revision after 0017, metadata-only. A start "
        "by a resident or junior doctor fills `pre_assessment_at`; only a consultant fills `consultant_started_at`. "
        "Done when: E13-S02-AC2 has its storage and `test_migrations.py` proves upgrade and downgrade.",
        [2], ["E13-S01:db"])
    s.t("be-call", "BE", "be", 8,
        "Implement Call next, Skip and Recall with idempotent writes",
        "Add `Queue.call_next` and `Queue.skip` in `scheduling/app/queue.py` behind "
        "`POST /api/v1/queue/rooms/{room_id}/call-next` and `POST /api/v1/queue/tokens/{token_id}/status` (LLD). "
        "Call next picks the next token with the E13-S01 ordering policy, sets `called_at`, writes `queue_events` "
        "`called` and emits `queue.called` (SSE and the E13-S05 update within 5 s). The `Idempotency-Key` makes a "
        "retried tap return the first result and never advance twice. Skip after the recall time (branch setting "
        "`queue.recall_minutes`, default 3) moves the token to the recall list; a second skip sets status "
        "`no_show` with KPI 22 exclusion reason `left_without_being_seen`. Tenant B and out-of-scope branches get "
        "404, a role without the queue permission 403; audit `queue.call_next`. "
        "Done when: E13-S02-AC1, AC3, AC5 and AC6 pass in `" + BE_TESTS + "/integration/scheduling/test_queue_call.py`.",
        [1, 3, 5, 6], ["E13-S01:be", "P3-S05-T02"])
    s.t("be-start", "BE", "be", 4,
        "Record Start with the consultant rule for the KPI 22 clock",
        "Serve `POST /api/v1/queue/tokens/{token_id}/start` (LLD api-scheduling). The roster role of the signed-in "
        "doctor decides: consultant sets `consultant_started_at` once with source `doctor_tap` and "
        "`started_by_role`; resident or junior doctor sets `pre_assessment_at` only. Audit `queue.start` with actor, "
        "token ID and request ID. "
        "Done when: E13-S02-AC2 and AC6 pass in `test_queue_call.py`.",
        [2, 6], ["db", "be-call"])
    s.t("be-his", "BE", "be", 4,
        "Accept the HIS consult-start event without overwriting an earlier start",
        "Handle the consult-start notice that the E04 FHIR adapter maps from the HIS (Encounter moving to "
        "in-progress, or the vendor adapter's event) in `scheduling/app/handlers.py`: set `consultant_started_at` "
        "with source `his` only when it is empty, and make a later doctor tap a no-op for that field. "
        "Done when: E13-S02-AC4 passes with a recorded FHIR fixture in `test_queue_call.py`.",
        [4], ["be-start", "E04-S03-T03"])
    s.t("fe", "FE", "fe", 4,
        "Make doctor queue writes safe on a flaky tablet connection",
        "In `apps/web/features/queue/use-doctor-queue.ts`: Call next, Skip and Start send an `Idempotency-Key`, "
        "never update optimistically (frontend LLD 12.11), show Not saved with Retry when the outcome is unknown, "
        "and retry with the same key; the list refreshes on `queue.token_changed` with the 30 s polling fallback. "
        "Done when: Vitest proves E13-S02-AC5 (no silent state change, same key on retry).",
        [1, 5], ["be-call", "be-start"])
    s.t("ui", "FE", "ui", 6,
        "Build the doctor queue view with large Call next, Skip, Start and Pause targets",
        "Add `apps/web/features/queue/doctor-queue.tsx` to `/queue` for the DOC role: current token, next tokens, "
        "Call next, Skip, Start and Pause buttons of at least 44 x 44 px, the Not saved and Retry state, "
        + STAFF_LANG + ", following the slotsense-design skill. "
        "Done when: the CI part of E13-S02-AC7 passes (Playwright, axe and target size).",
        [5, 7], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review queue actions for scope, role and idempotency",
        "Verifies CTL-15 (404 for tenant B and out-of-scope branches, 403 for a role without the permission), "
        "CTL-16, CTL-24 (one advance per Idempotency-Key) and CTL-57 (audit `queue.call_next`, `queue.start`). "
        "Done when: E13-S02-AC6 is confirmed and findings are closed or logged.",
        [6], ["be-start"])
    s.t("doc", "DOC", "be", 1,
        "Document call next, start and status endpoints",
        "Update `docs/api/staff-api.md` and route descriptions for call next, start and status, including the "
        "recall time and the second-skip rule. "
        "Done when: the guide covers E13-S02-AC1 to AC3.",
        [1, 2, 3], ["be-start"])
    s.qa(8, "Automate every E13-S02 criterion",
         "Integration tests `" + BE_TESTS + "/integration/scheduling/test_queue_call.py` (AC1 order, `called_at` and "
         "the outbox event inside 5 s; AC2 consultant versus resident; AC3 recall and second skip; AC4 HIS start not "
         "overwritten; AC6 404/403 matrix and audit) with " + ISO + "; `" + WEB_E2E + "/doctor-queue.spec.ts` with "
         "the network cut for AC5 and a " + A11Y + " plus 44 px target checks (AC7). "
         "Done when: all seven criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "be-his", "sec"])
    return s


def s03() -> Story:
    s = Story("E13-S03")
    s.t("db", "DB", "db", 2,
        "Allow a break as a `doctor_delays` reason for queue pauses",
        "Widen the CHECK on `doctor_delays.reason_code` (data LLD 3.6) with `break`, so a pause is one "
        "`doctor_delays` row whose `cleared_at` marks the resume. The story lists no DB layer; this is the smallest "
        "schema change that stores a pause. "
        "Done when: E13-S03-AC3 has its storage and `test_migrations.py` proves upgrade and downgrade.",
        [3], ["E13-S01:db"])
    s.t("be", "BE", "be", 8,
        "Implement priority override and transfer with reasons and audit",
        "Add `Queue.override_priority` and `Queue.transfer` behind `POST /api/v1/queue/tokens/{token_id}/priority` "
        "and `POST /api/v1/queue/tokens/{token_id}/transfer` (LLD api-scheduling). Override takes a reason code from "
        "the tenant list (mapped to `queue_tokens.priority_reason` values elderly, disability, pregnancy, "
        "emergency_referral), sets kind `priority` and moves the token to the next call position; audit "
        "`queue.priority_override` stores reason, actor and previous position. Transfer creates the token in the "
        "target doctor's queue with `transferred_from_id`, the same label and the original `arrived_opd_at`, marks "
        "the old token `transferred`, emits `queue.token_changed`, and the channels handler sends one WhatsApp "
        "message naming the new room; audit `queue.transfer`. Only front-desk and branch-admin roles may act "
        "(403 otherwise); tenant B tokens and doctors return 404. "
        "Done when: E13-S03-AC1, AC2, AC4 and AC5 pass in `" + BE_TESTS + "/integration/scheduling/test_queue_override.py`.",
        [1, 2, 4, 5], ["E13-S01:be", "P3-S05-T02", "P4-S07-T01", "E03-S04-T03"])
    s.t("be-pause", "BE", "be", 6,
        "Pause and resume a doctor's queue and shift every ETA",
        "Serve `POST /api/v1/queue/doctors/{doctor_id}/pause` and `.../resume` (LLD api-scheduling). Pause writes a "
        "`doctor_delays` row with reason `break` and the duration; while it is open Call next returns 409 "
        "`QUEUE_PAUSED`. The ETA service (E13-S07) adds the remaining pause time to every ETA in that queue and the "
        "update rules of E13-S05 decide which patients hear about it. Audit `queue.pause`; tenant B doctors return 404. "
        "Done when: E13-S03-AC3 to AC5 pass in `test_queue_override.py`.",
        [3, 4, 5], ["db", "E13-S02:be-call", "E13-S07:be"])
    s.t("fe", "FE", "fe", 2,
        "Add override, transfer and pause calls to the queue data layer",
        "Client calls with `Idempotency-Key`, zod schemas and problem-code messages (`FORBIDDEN`, `NOT_FOUND`, "
        "`QUEUE_PAUSED`) in `apps/web/features/queue/use-token-actions.ts`. "
        "Done when: Vitest covers the mappings used by E13-S03-AC4 and AC5.",
        [4, 5], ["be", "be-pause"])
    s.t("ui", "FE", "ui", 6,
        "Build override, transfer and pause controls on `/queue`",
        "Add `apps/web/features/queue/token-actions.tsx`: reason picker from the tenant list, doctor and room "
        "picker for transfer, pause dialog with duration and a visible paused state, " + STAFF_LANG + ", per the "
        "slotsense-design skill. "
        "Done when: the CI part of E13-S03-AC6 passes and AC1 to AC3 are reachable by keyboard.",
        [1, 2, 3, 6], ["fe"])
    s.t("sec", "SEC", "sec", 2,
        "Review the override, transfer and pause role matrix",
        "Verifies CTL-15 (403 for roles without the permission, 404 across tenants), CTL-16 and CTL-57 "
        "(`queue.priority_override`, `queue.transfer`, `queue.pause` with actor and request ID). "
        "Done when: E13-S03-AC4 and AC5 are confirmed.",
        [4, 5], ["be", "be-pause"])
    s.t("doc", "DOC", "be", 1,
        "Document the override, transfer and pause endpoints",
        "Update `docs/api/staff-api.md` with the priority, transfer, pause and resume endpoints and `QUEUE_PAUSED`. "
        "Done when: the guide covers E13-S03-AC1 to AC3.",
        [1, 2, 3], ["be-pause"])
    s.qa(6, "Automate every E13-S03 criterion",
         "Integration tests in `" + BE_TESTS + "/integration/scheduling/test_queue_override.py` (AC1 position and "
         "audit; AC2 label and arrival kept, exactly one WhatsApp message through the fake channel adapter; AC3 call "
         "next refused and ETAs shifted; AC4 403; AC5 404 and audit) with " + ISO + "; `" + WEB_E2E +
         "/queue-actions.spec.ts` with a " + A11Y + " (AC6). "
         "Done when: all six criteria pass in CI and the manual screen-reader pass is recorded.",
         ["ui", "sec"])
    return s


def s04() -> Story:
    s = Story("E13-S04")
    s.t("db", "DB", "db", 3,
        "Create `display_devices` with room scope in revision 0017",
        "Add `display_devices` as data LLD 3.6 specifies, including `rooms text[]`, with " + RLS + ". The admin "
        "creates the row first (status `pairing`); the pairing code and the device token are stored only as hashes "
        "(`pairing_code_hash` with `pairing_expires_at`, `device_token_hash`). The story lists no DB layer; the "
        "table is needed for pairing. "
        "Done when: E13-S04-AC1 and AC4 have their storage and `test_migrations.py` passes.",
        [1, 4], ["P2-S04-T05"])
    s.t("be-pair", "BE", "be", 6,
        "Pair a screen by the code it shows, which the admin enters in the console, and revoke it",
        "In `scheduling/app/displays.py` (E13-S04-AC1 as reworded: the TV shows the code, the admin enters it; "
        "endpoints per RENAMES and LLD 7.3). The branch admin creates the screen for a branch and rooms with "
        "`POST /api/v1/display-devices`; the TV opens the display URL for that device and calls "
        "`POST /api/v1/display-devices/{device_id}/pairing-codes` (no session, rate-limited per IP), which stores the "
        "hash of a random 6-digit code valid 10 minutes and shows the code; the admin enters it in the console "
        "through `POST /api/v1/display-devices/{device_id}/pair`, which consumes the code (it works once) and lets "
        "the TV's next call receive a read-only device token as an httpOnly cookie scoped to the display path, with "
        "no staff session; until then `GET /api/v1/queue/display` answers 401. "
        "`DELETE /api/v1/display-devices/{device_id}` revokes. Audit `display.create`, `display.pair` and "
        "`display.revoke` with actor or device ID, branch and rooms. "
        "Done when: E13-S04-AC1 and AC6 pass in `" + BE_TESTS + "/integration/scheduling/test_displays.py`, "
        "including a second use and an 11-minute-old code refused.",
        [1, 6], ["db", "P2-S08-T02"])
    s.t("be-feed", "BE", "be", 6,
        "Serve the display feed with token and room only, and cut it off on revoke",
        "Serve `GET /api/v1/queue/display` and the SSE stream `GET /api/v1/queue/display/events` (LLD "
        "api-scheduling), authenticated only by the device token, which no other router accepts. The feed lists "
        "called token labels and rooms for the device's rooms, never a name, phone, UHID or a department marked "
        "`branch_departments.is_sensitive` (E13-S09). Each request re-checks the token, so a revoked device stops "
        "within 60 s and its stream closes; a tenant B room ID returns 404. "
        "Done when: E13-S04-AC2 and AC4 pass in `test_displays.py`, including the 5 s path from `queue.called`.",
        [2, 4], ["be-pair", "E13-S02:be-call", "E13-S09:be"])
    s.t("fe", "FE", "fe", 4,
        "Build the display data layer: request a code, wait for pairing, detect stale data",
        "In the unpaired and paired states of `/queue/display/[screenId]` (outside the staff layout, no staff "
        "session): request a pairing code for the device and poll until the admin pairs it or the 10 minutes run "
        "out (then request a new code), treating 401 from the feed as unpaired, then the SSE subscription with polling fallback and a staleness timer that "
        "switches to Reconnecting with the last update time after 30 s without data and clears the token list "
        "instead of showing it as current. "
        "Done when: Vitest proves the code refresh of E13-S04-AC1 and AC3 with a fake clock.",
        [1, 3], ["be-feed"])
    s.t("ui", "FE", "ui", 8,
        "Design the waiting-hall screen with its unpaired code state, and the admin pairing form",
        "On `/queue/display/[screenId]`: the unpaired state shows the 6-digit code large with its expiry (RENAMES: "
        "no separate pairing route); the paired layout for 1920x1080 has token text at least 48 px and 7:1 "
        "contrast, the room label alternating between English and the tenant's regional language every 10 s, and "
        "the Reconnecting banner. In the Display screens section of `/settings/branches/[branchId]` (frontend LLD "
        "12.5) the admin creates a screen with its rooms, enters the code the TV shows, and lists or revokes "
        "screens, " + STAFF_LANG + ", per the slotsense-design skill. "
        "Done when: E13-S04-AC5 passes in Playwright at 1920x1080 and AC1 and AC3 are visible in the flow.",
        [1, 3, 5], ["fe"])
    s.t("sec", "SEC", "sec", 3,
        "Review the display token scope and the pairing flow",
        "Verifies CTL-15 (device token reads only its own room feed; tenant B room 404; feed 401 until paired), "
        "CTL-02 (code requests and code entries rate-limited; single use; 10-minute expiry; code stored hashed), CTL-42 (no names, UHIDs or sensitive departments "
        "on screen) and CTL-57 (display audit entries). "
        "Done when: E13-S04-AC1, AC2 and AC4 are confirmed by a test that calls every other API with a device token.",
        [1, 2, 4], ["be-feed"])
    s.t("doc", "DOC", "be", 1,
        "Document display pairing and the display feed",
        "Update `docs/api/staff-api.md` with the display endpoints and add a short runbook entry in "
        "`docs/operations/runbook.md` on pairing (the admin types the code the screen shows) and revoking a screen. "
        "Done when: the docs describe E13-S04-AC1 and AC4.",
        [1, 4], ["be-feed"])
    s.qa(8, "Automate every E13-S04 criterion",
         "`" + BE_TESTS + "/integration/scheduling/test_displays.py` (AC1 screen created by the admin, code issued to "
         "the TV and entered by the admin within 10 minutes, single use and expiry, 401 before pairing, branch and "
         "room scope; AC2 content filter and 5 s "
         "delivery; AC4 revoke within 60 s and every other API refused; AC6 audit) with " + ISO + "; `" + WEB_E2E +
         "/display.spec.ts` (AC1 pairing end to end, AC3 Reconnecting after 30 s, AC5 sizes, contrast and the 10 s "
         "language switch at 1920x1080). "
         "Done when: all six criteria pass in CI.",
         ["ui", "sec"])
    return s


def s05() -> Story:
    s = Story("E13-S05")
    s.t("db", "DB", "db", 2,
        "Store per-visit update state and the opt-out on `queue_tokens`",
        "Add `updates_opted_out_at`, `updates_sent` (smallint default 0), `last_update_position`, "
        "`last_update_eta_low_min` and `last_update_eta_high_min` to `queue_tokens` as data LLD 3.6 now specifies. "
        "The story lists no DB layer; these columns let the sender decide on material change and honour the cap. "
        "Done when: E13-S05-AC2 and AC3 have their storage and `test_migrations.py` passes.",
        [2, 3], ["E13-S01:db"])
    s.t("be-policy", "BE", "be", 4,
        "Decide when a queue change is material enough to message",
        "Pure policy in `scheduling/domain/queue_updates.py`: send on token issue; afterwards only when the "
        "position reaches `queue.update_position` (default 3) or the ETA range moves by `queue.update_eta_shift_minutes` "
        "(default 15) or more; never after `queue.update_cap` messages per visit (default 4) or an opt-out. "
        "Done when: unit tests prove E13-S05-AC1 to AC3 decisions, including the cap boundary.",
        [1, 2, 3])
    s.t("be", "BE", "be", 8,
        "Send queue position updates through the notification service in the patient's language",
        "Handler in `scheduling/app/queue_updates.py` for `queue.token_issued`, `queue.called`, "
        "`queue.token_changed` and ETA recomputes: apply the policy, then call `Outbound.send(message, purpose)` "
        "(P4-S07-T01) with purpose `queue_update`, creating a `notifications` row of kind `queue_update` with the "
        "utility template in the patient's preferred language naming first name, token, room, position and ETA "
        "range; fallback chain WhatsApp only unless `queue.sms_updates` is on. A reply STOP UPDATES "
        "on the visit's conversation sets `updates_opted_out_at` and stops further updates for that visit. Message "
        "rows carry token ID, template, language and provider message ID under the tenant; no body is logged. "
        "Done when: E13-S05-AC1, AC2, AC3 and AC6 pass in `" + BE_TESTS + "/integration/scheduling/test_queue_updates.py`.",
        [1, 2, 3, 6], ["db", "be-policy", "E13-S02:be-call", "E13-S07:be", "P4-S07-T01", "E10-S05-T02"])
    s.t("int", "INT", "int", 4,
        "Use the tenant's own WhatsApp number and templates for queue updates, with bounded retries",
        "In the WhatsApp adapter path used by the sender: 10 s timeout, 3 retries with jittered backoff (P4-S05-T01), "
        "then drop the update with no SMS unless enabled, no usage event and a `queue_update_failed` OpenTelemetry "
        "counter; resolve the template by name and locale from the tenant's approved `message_templates` and send "
        "only from the tenant's `channel_accounts` number. A message Meta accepts carries purpose `queue_update` on "
        "its send record, so the one usage event that E03-S09 writes from Meta's status has that purpose (E13-S10). "
        "Done when: E13-S05-AC4 to AC6 pass with a fake Meta server in `test_queue_updates.py`.",
        [4, 5, 6], ["be", "E03-S04-T03", "P4-S05-T01"])
    s.t("sec", "SEC", "sec", 2,
        "Review queue updates for message hygiene, opt-out and tenant binding",
        "Verifies CTL-37 (first name and token only, nothing clinical), CTL-30 (tenant A number and templates only), "
        "CTL-44 (STOP UPDATES honoured) and CTL-58 (no body, no full phone number in logs). "
        "Done when: E13-S05-AC1, AC3 and AC6 are confirmed.",
        [1, 3, 6], ["int"])
    s.qa(6, "Automate every E13-S05 criterion",
         "`" + BE_TESTS + "/integration/scheduling/test_queue_updates.py` with a fake WhatsApp server: AC1 Hindi "
         "template content, AC2 threshold and cap, AC3 STOP UPDATES, AC4 timeout and 5xx retries with no SMS, no "
         "usage and the metric, AC5 exactly one usage event per Meta message ID with purpose `queue_update`, AC6 "
         "tenant number, template and log fields without body. "
         "Done when: all six criteria pass in CI.",
         ["int", "sec"])
    return s


STORIES = [s01, s02, s03, s04, s05]
