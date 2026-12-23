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
slot {branch_id, branch_name, start, end, time_zone}, fee_paise }`, so the confirmation names the person.
A retry with the same key answers the same booking with `Idempotent-Replayed: true`; the same key with another
body is `409 IDEMPOTENCY_CONFLICT`.

| Problem | When |
|---|---|
| `409 SLOT_TAKEN` | another booking took the time first; `alternatives[]` lists the next free times |
| `409 SLOT_UNAVAILABLE` | the time is not open: outside hours, on leave or a holiday, past or outside the window |
| `409 LIMIT_REACHED` | the person's limits, counted per person: `reason` `max_upcoming` or `same_doctor_same_day` |
| `503 HIS_UNAVAILABLE` | the branch's hospital system masters its slots and does not answer |

Not yet: the LLD's slot hold (`POST /slot-holds`, a countdown while the patient confirms) comes with the
widget's booking (E03-S07-T01). Without it the Confirm can lose a race, never double-book: the database's slot
guard settles it and the answer is `SLOT_TAKEN`.
