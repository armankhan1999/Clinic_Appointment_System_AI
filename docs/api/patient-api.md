# Patient API: doctor directory and booking

The patient API is mounted at `/api/patient/v1` (`apps/backend/src/clinic/api/patient_app.py`). The hospital is
taken from the request's `Host` only (backend LLD 7.4). Errors are RFC 9457 problem details with an UPPER_SNAKE
`code`. This page covers the doctor directory of E09-S03 (`clinic/org/api/patient_directory.py`) and booking
from it (E06-S03-T04, `clinic/scheduling/api/patient.py`).

## The order rule (E09-S03-AC1)

Every list has one order, and the response names it in `order_rule`
(`next_free_slot_then_distance_then_language`):

1. the earliest free slot in the next 14 days; a doctor with none comes last;
2. then the distance from the patient's shared location, or from the chosen city, to the doctor's nearest
   branch; a branch in the chosen city counts as 0 km;
3. then whether the doctor speaks the patient's language;
4. then the name, only so that the order is stable.

Nothing else moves a doctor: there is no field for paid placement, sponsorship, boosting or ratings
(`apps/backend/tests/unit/org/test_no_paid_placement.py` fails if one is added). The patient app states the rule
on the page in the same words:

- en: "Sorted by the earliest free time, then the nearest branch, then the language you speak. No doctor can pay
  to be shown higher."
- hi: "सबसे जल्दी खाली समय, फिर सबसे पास की शाखा, फिर आपकी भाषा के क्रम में। कोई डॉक्टर पैसे देकर ऊपर नहीं दिख सकता।"

## `GET /doctors`

No sign-in; rate class P. Published, active doctors with at least one active branch whose patient channels are
not paused.

| Query | Rule | Effect |
|---|---|---|
| `q` | text, 1-60 | specialty or department name contains it (case-insensitive) |
| `language` | language tag | a doctor who speaks it comes first among equals |
| `city` | text, 1-80 | branches in this city count as nearest |
| `latitude`, `longitude` | both or neither, WGS 84 | distance to the nearest branch, in km |
| `branch` | text, 1-120 | only doctors at a branch whose name contains it |
| `within_days` | 1-14 | only doctors with a free slot within this many days |
| `cursor` | from `next_cursor` | the next page |

Answer `200`: `{ "items": [Doctor], "next_cursor": string | null, "order_rule": string }`, 20 doctors a page.
A cursor of another list, or of a doctor who has left the list, answers `422 INVALID_CURSOR`: start again.

`Doctor`: `slug`, `name`, `specialty`, `department`, `qualifications`, `languages`, `consult_modes`, `bio`
(approved bios only), `bio_ai_assisted`, `fee_paise` (the listed new-visit fee at the branch of the next slot),
`registration_council`, `registration_number`, `hpr_id`, `registration_checked`, `branches[] {name, city}`,
`next_slot {start, branch_name, time_zone} | null`, `distance_km | null`. A field the hospital hides
(`profiles.visible_fields`, E09-S08) is `null`; the name, registration council and number are always shown.

## `GET /doctors/{slug}`

The same `Doctor` for one published profile. Anything else, including another hospital's doctor, is
`404 NOT_FOUND`.

## `GET /availability?doctor={slug}`

No sign-in, rate class P (E06-S03-T04). The free, bookable times of one published doctor in the hospital's
booking window, in time order, at branches whose patient channels are open. No patient data.

Answer `200`: `{ "doctor_name": string, "slots": [{ "branch_id", "branch_name", "start", "end", "time_zone" }] }`.
`start` and `end` are UTC instants; show them on the clock of `time_zone`, the branch's. A doctor who is not
published is `404 NOT_FOUND`.

## `POST /appointments`

Signed-in holder (OTP session), `X-CSRF-Token`, `Idempotency-Key` required, rate class P (E06-S03-AC3, AC5).

Body: `{ "person_id": uuid, "doctor": slug, "branch_id": uuid, "start": instant }`. `person_id` is the picker's
choice and is bound to the signed-in holder: a person this holder may not book for answers `404 NOT_FOUND`, the
same as one that does not exist, and is audited as `security.idor_attempt`. Nothing is booked before this call,
which the patient app sends only from its Confirm button.

Answer `201`: `{ appointment_id, reference, status, person_name, relationship, date_of_birth, doctor_name,
slot {branch_id, branch_name, start, end, time_zone}, fee_paise, payment }`, so the confirmation names the person.

Pay-to-confirm (E19-S02): in a department the hospital set to take payment first, `status` is `pending_payment`
and `payment` is `{ intent_id, amount_paise, expires_at }`: the fee from the fee master (never the client's), and
the end of the hold, after which the slot is released. The payment link is made after the booking commits and is
sent to the patient by message; it is never in this answer. When the gateway does not make the link after 3
attempts the hold is released at once and the answer is `status: hold_expired` with `payment: null` (the patient
is told to try again). When the gateway cannot take payments now the hospital's fallback applies: `status:
booked_pay_at_counter` (pay at the counter), or `503 PAYMENT_UNAVAILABLE` with nothing booked and a call-back
offered. Only a verified gateway capture turns `pending_payment` into `booked`; a browser's return from the
payment page changes nothing. Otherwise `payment` is `null`.
A retry with the same key answers the same booking with `Idempotent-Replayed: true`; the same key with another
body is `409 IDEMPOTENCY_CONFLICT`.

| Problem | When |
|---|---|
| `409 SLOT_TAKEN` | another booking took the time first; `alternatives[]` lists the next free times |
| `409 SLOT_UNAVAILABLE` | the time is not open: outside hours, on leave or a holiday, past or outside the window |
| `409 LIMIT_REACHED` | the person's limits, counted per person: `reason` `max_upcoming` or `same_doctor_same_day` |
| `503 HIS_UNAVAILABLE` | the branch's hospital system masters its slots and does not answer |
| `503 PAYMENT_UNAVAILABLE` | the department takes payment first, the gateway cannot take it now and the hospital's fallback is Pause |

`hold_id` (from `POST /slot-holds`) is required: the booking converts that hold. A used or lapsed hold is
`409 HOLD_EXPIRED`. The family link is checked again inside the booking's transaction, so a person removed
meanwhile is `404 NOT_FOUND` and nothing is booked.

## `POST /slot-holds` and `DELETE /slot-holds/{hold_id}`

Signed-in holder, `X-CSRF-Token`, `Idempotency-Key` on the POST, rate class P (E03-S07-T01). Body
`{ "doctor": slug, "branch_id": uuid, "start": instant }` holds the time for 5 minutes for this holder:
`201 { hold_id, doctor_name, slot, expires_at, server_time }`; count down with `expires_at - server_time`, not
the phone's clock. A holder keeps one time: a new hold lets go of the previous one, and a second hold racing it
is `409 CONFLICT` reason `hold_exists`. A time held or booked by someone else is `409 SLOT_TAKEN` with
`alternatives[]`. `DELETE` lets the time go (`204`); another holder's hold is `404`.

## `GET /family` and `POST /family`

Signed-in holder; `POST` needs `X-CSRF-Token` and `Idempotency-Key`; rate class P (E06-S02). The holder is the
session's account holder, never a value in the body.

`GET /family?locale=` answers `{ members: [Member], max_members, room_left, relationships: [{ code, label }],
consent_texts: [{ kind, notice_version_id, version_no, locale, body }], today }`: the relationships this hospital
offers in the asked language (`self` only while the holder is not on the list) and the adult and guardian consent
texts in force. `today` is the hospital's date, for the date-of-birth limits.

`POST /family` body `{ full_name, date_of_birth, sex, relationship, notice_version_id }` answers `201 Member`
(`{ person_id, link_id, full_name, relationship, date_of_birth, sex, can_book, is_guardian,
date_of_birth_waiting }`). One unit of work writes the person, the link and the consent record with the exact
notice version shown (the guardian text for a member under 18). A replay of the same key answers the first result
with `Idempotent-Replayed: true`. Refusals save nothing:

| Status and code | When |
|---|---|
| `422 VALIDATION_ERROR` | per field in `errors`: `required`, `invalid_name` (2 to 100 letters, no digits), `in_future`, `too_old`, `invalid_choice` (a sex or a relationship the hospital does not offer), `self_exists` on `/relationship`; `consent_changed` or `no_consent_text` on `/notice_version_id` |
| `409 MEMBER_EXISTS` | the same name and date of birth are already on this number; `member_id` names that member |
| `409 PLAN_LIMIT_REACHED` | reason `family_members` with `limit`: the hospital's limit per number (E06-S10). The screen says to ask at the front desk and never offers an upgrade |
| `409 CONFLICT` | reason `holder_not_active`: the number is blocked or erased |

## `PATCH /family/{person_id}` and `DELETE /family/{link_id}`

Signed-in holder, `X-CSRF-Token`, `Idempotency-Key` on the PATCH, rate class P (E06-S08).

PATCH body: any of `{ full_name, date_of_birth, sex }`; a field left out keeps its value. Name and sex change at
once. A new `date_of_birth` is saved in two calls: the first answers `200 { member, code_sent: { challenge_id,
destination_last4 }, review: null }` and changes nothing, after a code goes to the holder's own number; the
second, with `challenge_id` and the 6-digit `code`, answers `review: { change_request_id, date_of_birth }`: the
date waits for the front desk (`member.date_of_birth_waiting` is `true`) and the stored one stays until a
Registration desk or Front-desk executive approves it. A wrong code is `400 OTP_INVALID`; if neither WhatsApp nor
SMS sends the code, `503 PROVIDER_UNAVAILABLE` and nothing is recorded.

DELETE ends the link (`204`, again `204`); the person's hospital record stays. `409 CONFLICT` with reason
`visit_ahead` names the visit still ahead (`appointment_id`, `appointment_ref`, `start`, `doctor_name`,
`time_zone`); reason `self_link` for the holder's own link. Another number's person or link is `404` and
audited as `security.idor_attempt`. Ending a link closes that holder's waiting date-of-birth requests.

## Data rights: `GET /rights-requests` and `POST /rights-requests` (E02-S04)

`POST {kind: access|correction|erasure|grievance|nomination|withdrawal, person_id?}`, with `Idempotency-Key` (rate
class P). The request is about the holder, or about a person on their number; any other person gives `404`. An
`erasure` or `access` request about a person is taken only from that person's own account or from a guardian while
the person is under 18 by date of birth; anyone else gets `409` with `reason: not_the_data_principal` (D-99). It
starts `verified`, because the session signed in with a one-time code. `GET` (rate class R) lists the holder's own
requests, newest first, at most 50. Both answers give `reference`, `kind`, `status`, `received_at` and `due_at` (90
days after arrival); the list also gives `server_time`.

## Profile claims: `/family/claims`

Starting and verifying need no session: the claim's own code is the proof. Rate class O (E06-S06). An adult
whose parent added them takes over their own record from their own number, after a dispute window in which the
family can object (D-92; setting `PROFILE_CLAIM_DISPUTE_HOURS`, default 48).

`POST /family/claims?locale=` with `{ phone, channel? }` sends a code of purpose `profile_claim` to that number
and answers `201 { challenge: { challenge_id, expires_in_seconds, channel, destination_last4 }, consent_text }`.
`consent_text` is the published `consent_text` in that language (`{ notice_version_id, kind, locale, version_no,
body_text }`, or `null` before the hospital publishes one). The answer is the same whether or not any record
matches. `challenge_id` is the claim id.

`POST /family/claims/{claim_id}/verify` with `{ phone, code, full_name, date_of_birth, notice_version_id,
share_history?, caregiver_reminders? }` answers `200 { claim_id, role: "claimant", status: "pending",
completes_at, person_id: null, person_name: null, time_zone }`. The name is compared with case, spacing and
compatibility forms folded, and the date of birth exactly. Both must match exactly one person on another holder's
family who is nobody's own record yet. Nothing about the person moves yet: the claim waits until `completes_at`,
and in the same transaction a `profile_claim` notice (urgent, so quiet hours never hold it) goes to the claimant
and to every current caregiver. Audited `family.profile_claim_opened`.

When the window ends with no dispute, the job `profile_claims.complete_due` (every 5 minutes) completes the
claim if a channel took at least one caregiver's notice (sent, delivered or read; a `profile_claim` notice
passes channel opt-outs), else it holds the claim for the front desk (`status: "held"`). It first checks again
that the person, the claimant's number, its record group and the person's name and date of birth (kept on the
claim as a keyed hash) have not changed; a change cancels the claim. In one transaction, the claimant's number gets a `self` link, with the claimant's own
consent to the `consent_text` they agreed to (or a consent review, if the hospital published a newer one
meanwhile) and an identity verification `name_dob_match`. Every caregiver link ends `revoked` with `can_book`
false; it keeps `can_view_history` and `receives_reminders` only if the claimant set `share_history` or
`caregiver_reminders` (both default `false`). The caregivers' waiting date-of-birth requests close. Future
bookings stay as they are. Both sides are told. Audited `family.profile_claimed` with reason `claimed`.

Refusals:

| Status and code | When |
|---|---|
| `422 CLAIM_AGE_RESTRICTED` | the date of birth given is under 18 in the hospital's time zone; checked before anything is looked up |
| `422 VALIDATION_ERROR`, error `claim_not_matched` (pointer `""`) | no single person matches. It never says which detail failed. The attempt is undone, so the same code can be tried again, and it is counted in the audit log |
| `422 VALIDATION_ERROR`, error `claim_refused` | the third mismatch, or a match on a person another number already claims (that claim then waits for the desk): the code is used up and the claimant is sent to the front desk |
| `409 CONFLICT`, reason `own_profile_exists` | the number already has its own profile (the desk merges them, E07) |
| `409 CONFLICT`, reason `claim_pending` | the number already has an open claim; checked before anything is matched |
| `400 OTP_INVALID` / `OTP_EXPIRED` | wrong code, or a code that is used, old, or sent to another number; a replay of a completed claim gets `OTP_EXPIRED` |

A claimant whose earlier claim on the person was disputed or rejected gets `status: "held"`: only the front
desk can decide it. A refused claim leaves a review item for the front desk (`GET /api/v1/profile-claims`, staff API), with the
number's last four digits and no person.

With the OTP session (rate class P):

- `GET /family/claims` answers `{ claims: [...] }`: the open claims (`pending`, `disputed` or `held`) this number made,
  with `role: "claimant"` and no person, and those on persons of its family, with `role: "caregiver"`,
  `person_id` and `person_name`. Each has `claim_id`, `status`, `completes_at` and the hospital's `time_zone`.
- `POST /family/claims/{claim_id}/cancel` answers `204`: the claimant withdraws the claim and the caregivers are
  told. Repeating it answers `204` again. Another number's claim is `404`; a claim that already ended is
  `409 CONFLICT`, reason `claim_closed`. Audited `family.profile_claim_cancelled`.
- `POST /family/claims/{claim_id}/dispute` answers the claim with `status: "disputed"`: a caregiver of the
  person objects, and the claim waits for the front desk to uphold or reject it. Repeating it answers the same.
  The caller needs an active link to the person, else `404`; after `completes_at` it is `409 CONFLICT`, reason
  `dispute_window_ended`, and a claim that ended is `claim_closed`. Audited `family.profile_claim_disputed`.
