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
