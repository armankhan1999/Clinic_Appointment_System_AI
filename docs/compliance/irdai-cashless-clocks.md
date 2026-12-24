# IRDAI cashless clocks (E20-S06)

Status: **wording drafted, waiting for the compliance analyst's approval** (E20-S06-T06). The paragraph
numbers below come from the backlog (E20-S06) and have not yet been checked against the text of the IRDAI
Master Circular on Health Insurance Business (29 May 2024). Approve or correct them here before go-live.

## What the product does

| Clock | Starts | Stops | Limit | Cited |
|---|---|---|---|---|
| Pre-authorisation | `preauth_submitted` | `preauth_decided` (approved or rejected) | 1 hour | para 15(b) |
| Final approval at discharge | `final_auth_requested` | `final_approved` | 3 hours | para 16(a), 16(b) |

Times are the SlotSense AI server clock's (`insurance_case_events.recorded_at`), never a time typed by staff. A
wrong step is voided by a correction with a reason; nothing is edited or deleted. The timeline PDF prints each
step in UTC and hospital-local time with actor and source.

## Texts to approve

Email when the 1-hour clock runs out (to `insurance.manage` holders of the branch or hospital-wide):

> Subject: Pre-authorisation over 1 hour: INS-000123
>
> Insurance case INS-000123 at <branch> has had no pre-authorisation decision for over 1 hour (IRDAI para
> 15(b)). Open the case in SlotSense AI to follow up with the insurer or TPA.

Email when the 3-hour clock runs out (also to `payers.manage` holders):

> Subject: Final approval over 3 hours: INS-000123
>
> Insurance case INS-000123 at <branch> has waited over 3 hours for Final approved since Final authorisation
> was requested. Under IRDAI para 16(b), extra charges after 3 hours are borne by the insurer. Open the case
> in SlotSense AI to see the timeline and export it.

On the case screen: "Over 1 hour without a pre-authorisation decision (IRDAI para 15(b))." and "Final
authorisation requested <time>. After 3 hours without Final approved, extra charges are borne by the insurer
(IRDAI para 16(b))."

The texts are in `apps/backend/src/clinic/estimates/app/clock.py` and `apps/web/features/insurance/case-page.tsx`.
They carry the case number and branch only: no patient name, diagnosis or amount.
