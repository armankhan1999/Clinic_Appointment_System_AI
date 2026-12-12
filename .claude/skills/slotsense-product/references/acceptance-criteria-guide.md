# Acceptance criteria guide

A criterion is a test someone can write without asking a question. Given sets the state with concrete
data, When is one action by one actor, Then lists observable results (screen, message, response code,
database row, audit row, metering event).

## Rules

- Concrete values: "Given Dr. A has a free 10:30 slot on Tuesday at Branch 1", not "a slot exists".
- One action per When. Split compound behaviour into separate criteria.
- Then says what is visible or stored; never "the system handles it" or "works correctly".
- Times in the tenant's time zone in the text; storage is UTC (the test handles that).
- Error paths name the error code or message key (RFC 9457 `code`), not only "an error".
- No implementation detail (table names are fine in notes; criteria describe behaviour).
- Numbers that are product choices (expiry minutes, thresholds) come from the BRD or are tenant settings
  with a default; if neither, ask and mark the story not ready.

## Coverage list (each story, where it applies)

| Category | Typical criterion |
|---|---|
| Happy path | The main outcome for the persona |
| Validation and negatives | Invalid, missing, duplicate, past-date or over-limit input is rejected with the named message and nothing is saved |
| Permission | A role without the right gets 403 `forbidden`; a plan without the feature gets 403 `feature_not_in_plan`; an object in a branch or department outside the user's scope returns 404, like another tenant's (P3-S05-AC2) |
| Tenant isolation | A user of tenant A can never see, change or infer tenant B's data, including by ID, search, export and the assistant; another tenant's ID returns 404 `not_found`, never 200 or 403 (P2-S10-AC2) |
| Audit | The change writes an audit entry with actor, tenant, action, entity and request ID, and no personal data beyond the design |
| Metering and entitlement | Usage is counted once per billable unit; on a plan without the feature the action is unavailable with the upgrade message |
| Tenant settings | The hospital's setting changes the behaviour (with the default stated) |
| Accessibility and language | Keyboard-only completion, screen-reader labels, 4.5:1 contrast; patient text in English and Hindi at least, and each enabled language |
| External failure | Provider timeout or error gives the named fallback; retry policy applies; nothing is half-written |
| AI approval | The AI output is a draft or suggestion until the named person approves; on AI unavailability the manual path works |
| Compliance | The clause applies as written (consent before processing, two identifiers, no Aadhaar number, registration number shown, etc.) |

## Examples

Tenant isolation:
> Given tenant A has patient "Asha Verma" with phone +1 202-555-0101 and tenant B has no such patient,
> When a Front-desk executive of tenant B searches for "+1 202-555-0101",
> Then no result is shown and the response is identical to a search for an unknown number.

Audit:
> Given a Branch admin changes Dr. A's consultation fee from ₹500 to ₹600,
> When the change is saved,
> Then an audit entry records the actor, tenant, "fee.updated", the doctor and the request ID, and the
> before and after values are stored as hashes, not in the log line.

Metering:
> Given tenant A is on the Clinic plan with 1,000 WhatsApp conversations included this month,
> When the 1,001st conversation starts,
> Then it is recorded once as overage usage for tenant A and the conversation is not blocked.

AI approval:
> Given the assistant has drafted a reply to complaint C-17,
> When the Quality and NABH coordinator has not approved it,
> Then nothing is sent to the patient and the draft is labelled "AI draft".

External failure:
> Given the payment gateway does not answer within the configured timeout,
> When the Cashier creates a payment link,
> Then the Cashier sees "Payment link could not be created, try again" and no payment record is left in
> "pending" without a link.

Compliance (minors):
> Given a patient whose date of birth makes them 15 years old,
> When the monthly survey audience is built,
> Then the patient is excluded unless verified parental consent for surveys is recorded.

Values in examples are illustrations; real stories take their values from the BRD, tenant settings or a
recorded decision.

## Anti-patterns

- "The page loads quickly" -> name the NFR (for example NFR-PERF-1) and its budget instead.
- "Handle errors gracefully" -> name the failure, the message and the state afterwards.
- "AI suggests the best slot" -> AI never decides slots; say what the AI shows and who confirms.
- Criteria that restate the UI layout -> leave layout to the UI designer; state the behaviour.
- A story with only happy-path criteria -> not ready.
