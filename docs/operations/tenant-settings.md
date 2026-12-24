# Tenant settings

Per-hospital settings that change behaviour without code. Each lives in the tenant's own rows; a change is
audited with its before and after values. Endpoints: [`../api/staff-api.md`](../api/staff-api.md).

## Payment rules (F19, E19-S09)

Changed on the Payment rules page or with `PUT /api/v1/payment-rules` (`payments.rules.manage`, `If-Match`).
The hospital-wide values are stored under the `payments` key of `clinic_settings.settings_doc`; the switch and
hold of each branch department are columns of `branch_departments`. A missing or unreadable value takes its
default, so a damaged document never makes a patient pay more.

| Setting | Where | Allowed | Default | Why |
|---|---|---|---|---|
| Pay-to-confirm | `branch_departments.pay_to_confirm` | on or off per branch department | off | Never on an emergency department: refused with `422 EMERGENCY_NOT_GATED` and by the trigger `branch_departments_emergency_guard`. |
| Payment hold | `branch_departments.payment_hold_minutes`, else `payments.hold_minutes` | 15-30 minutes | 15 | The gateway's payment link cannot expire sooner than 15 minutes after it is made, so a shorter hold would free the slot while the link still takes money. |
| Refund tiers | `payments.refund_tiers` | up to 6 tiers, each 0-100 % at 0-720 hours before the slot | none (exceptions go to a finance manager) | Applied from the cancellation time to the slot's start; more than the tier allows waits for a second person's approval. |
| Gateway fallback | `payments.fallback_mode` | `pay_at_counter` or `pause` | `pay_at_counter` | While the hospital's gateway is down (breaker open) or not connected: Pay at counter books `booked_pay_at_counter` for the cashier; Pause books nothing and offers a call-back (`503 PAYMENT_UNAVAILABLE`). |
| Counter QR expiry | `payments.counter_qr_expiry_minutes` | 5-60 minutes | 15 | Long enough to open a UPI app, short enough that an abandoned QR closes during the visit. |

Values outside these limits return `422` with the field that is wrong. The limits are in
`apps/backend/src/clinic/payments/domain/rules.py`.

## Insurance settings (F20, E20-S09)

Changed on the Insurance settings page. Payers are rows of `payers` (`POST /api/v1/payers` and
`PATCH /api/v1/payers/{id}`, `payers.manage`); the estimate validity is the `validity_days` value under the
`estimates` key of `clinic_settings.settings_doc` (`PUT /api/v1/insurance-settings`, `payers.manage`, `If-Match`).

| Setting | Where | Allowed | Default | Why |
|---|---|---|---|---|
| Payer | `payers` row: code, name, kind (`insurer`, `tpa`, `government_scheme`, `corporate`), status | code 1-40 of `a-z 0-9 _`, unique per hospital and never changed | none | An inactive payer is not offered on new estimates or cases; existing ones keep it. |
| Non-payable items | `payers.non_payables_doc` | up to 200 items, each a code and a name of 1-120 visible characters | none | Shown on the estimate so the patient sees what the policy will not pay. |
| Document checklist | `payers.checklist_doc` | up to 50 items, each with a required flag | none | Copied into the case when it opens (`insurance_cases.checklist_doc`, revision 0054): a later change applies only to cases opened after it. |
| TPA desk contact | `payers.desk_contact` | a work phone or email, up to 254 characters | none | A work contact of the hospital or the payer, never a patient's. |
| Estimate validity | `estimates.validity_days` | 1-90 days | 7 | A later change never moves the date on an estimate already issued. |

Values outside these limits return `422` with a pointer to the wrong field, for example `/validity_days` or
`/checklist/2/name`. Saving the same values again writes no audit row and keeps the version. The limits are in
`apps/backend/src/clinic/estimates/domain/insurance.py`.
