import { z } from "zod";

import { apiRequest, apiRequestWithEtag, buildUrl } from "./staff-client";

/*
 * Payments (E19; backend LLD 7.3 payment-gateways, payment-rules, payment-intents, refund-requests).
 * Amounts are integer paise on the wire; only the screen turns them into rupees. Tokens and webhook secrets
 * never come back from the server.
 */

const instant = z.string();
const paise = z.number().int();

export const gatewayAccountSchema = z.object({
  id: z.string(),
  provider: z.string(),
  status: z.string(),
  merchant_account_id: z.string(),
  branch_id: z.string().nullable(),
  access_expires_at: instant.nullable(),
  last_verified_at: instant.nullable(),
  revoked_at: instant.nullable(),
  connected_at: instant,
  incoming: z.enum(["active", "awaiting_route_approval"]),
  capabilities: z.object({
    payment_links: z.boolean(),
    single_use_qr: z.boolean(),
    native_whatsapp_card: z.boolean(),
    settlement_report: z.boolean(),
  }),
  version: z.number().int(),
});
export type GatewayAccount = z.infer<typeof gatewayAccountSchema>;

const tierSchema = z.object({ min_hours_before: z.number().int(), percent: z.number().int() });
export type RefundTier = z.infer<typeof tierSchema>;

const departmentRuleSchema = z.object({
  branch_id: z.string(),
  branch_name: z.string(),
  department_id: z.string(),
  department_name: z.string(),
  is_emergency: z.boolean(),
  pay_to_confirm: z.boolean(),
  hold_minutes: z.number().int().nullable(),
});
export type DepartmentRule = z.infer<typeof departmentRuleSchema>;

export const paymentRulesSchema = z.object({
  rules: z.object({
    hold_minutes: z.number().int(),
    refund_tiers: z.array(tierSchema),
    fallback: z.enum(["pay_at_counter", "pause"]),
    counter_qr_minutes: z.number().int(),
  }),
  departments: z.array(departmentRuleSchema),
  version: z.number().int(),
});
export type PaymentRules = z.infer<typeof paymentRulesSchema>;

export const intentSchema = z.object({
  id: z.string(),
  purpose: z.string(),
  status: z.string(),
  channel: z.string(),
  amount_paise: paise,
  currency: z.string(),
  appointment_id: z.string().nullable(),
  appointment_ref: z.string().nullable(),
  branch_id: z.string().nullable(),
  expires_at: instant,
  link_sent: z.boolean(),
  link_cancel_pending: z.boolean(),
  created_at: instant,
  version: z.number().int(),
});
export type PaymentIntent = z.infer<typeof intentSchema>;

const intentPageSchema = z.object({ items: z.array(intentSchema), next_cursor: z.string().nullable() });
export type IntentFilter = "open" | "paid" | "closed" | "all";

export const intentDetailSchema = z.object({
  intent: intentSchema,
  payments: z.array(
    z.object({
      id: z.string(),
      provider_payment_id: z.string(),
      method: z.string(),
      amount_paise: paise,
      status: z.string(),
      verified_via: z.string(),
      captured_at: instant.nullable(),
      refundable_paise: paise,
    }),
  ),
  refunds: z.array(
    z.object({
      id: z.string(),
      payment_id: z.string(),
      amount_paise: paise,
      status: z.string(),
      rule: z.string(),
      needs_approval: z.boolean(),
      created_at: instant,
    }),
  ),
});
export type IntentDetail = z.infer<typeof intentDetailSchema>;

export const refundSchema = z.object({
  id: z.string(),
  payment_id: z.string(),
  provider_payment_id: z.string(),
  amount_paise: paise,
  rule: z.string(),
  reason_code: z.string(),
  status: z.string(),
  needs_approval: z.boolean(),
  requested_by: z.string().nullable(),
  approved_by: z.string().nullable(),
  requested_by_you: z.boolean(),
  provider_refund_id: z.string().nullable(),
  created_at: instant,
  processed_at: instant.nullable(),
  version: z.number().int(),
});
export type RefundRequest = z.infer<typeof refundSchema>;

const refundPageSchema = z.object({ items: z.array(refundSchema), next_cursor: z.string().nullable() });
export type RefundFilter = "pending_approval" | "open" | "done" | "all";

export const quoteSchema = z.object({
  payment_id: z.string(),
  provider_payment_id: z.string(),
  captured_paise: paise,
  already_refunded_paise: paise,
  allowed_paise: paise,
  percent: z.number().int(),
  hours_before: z.number().nullable(),
  tier_min_hours: z.number().int().nullable(),
});
export type RefundQuote = z.infer<typeof quoteSchema>;

export const getGatewayAccounts = (signal?: AbortSignal) =>
  apiRequest("/payment-gateways", z.array(gatewayAccountSchema), { signal });

export const startRazorpayConnect = (idempotencyKey: string) =>
  apiRequest("/payment-gateways/razorpay/connect", z.object({ authorize_url: z.string().url() }), {
    method: "POST",
    idempotencyKey,
  });

export const disconnectGateway = (account: GatewayAccount) =>
  apiRequestWithEtag(`/payment-gateways/${encodeURIComponent(account.id)}/disconnect`, gatewayAccountSchema, {
    method: "POST",
    ifMatch: `"${account.version}"`,
  });

export const getPaymentRules = (signal?: AbortSignal) => apiRequest("/payment-rules", paymentRulesSchema, { signal });

export type RulesChange = {
  hold_minutes: number;
  refund_tiers: RefundTier[];
  fallback_mode: "pay_at_counter" | "pause";
  counter_qr_expiry_minutes: number;
  departments: { branch_id: string; department_id: string; pay_to_confirm: boolean; hold_minutes: number | null }[];
};

export const savePaymentRules = (change: RulesChange, version: number) =>
  apiRequest("/payment-rules", paymentRulesSchema, { method: "PUT", body: change, ifMatch: `"${version}"` });

export const getIntents = (status: IntentFilter, cursor: string | null, signal?: AbortSignal) =>
  apiRequest("/payment-intents", intentPageSchema, { query: { status, cursor: cursor ?? undefined }, signal });

export const getIntent = (id: string, signal?: AbortSignal) =>
  apiRequest(`/payment-intents/${encodeURIComponent(id)}`, intentDetailSchema, { signal });

export const resendLink = (id: string, idempotencyKey: string) =>
  apiRequest(`/payment-intents/${encodeURIComponent(id)}/links`, intentSchema, { method: "POST", idempotencyKey });

export const cancelIntent = (id: string) =>
  apiRequest(`/payment-intents/${encodeURIComponent(id)}/cancel`, intentSchema, { method: "POST" });

export const getRefunds = (status: RefundFilter, cursor: string | null, signal?: AbortSignal) =>
  apiRequest("/refund-requests", refundPageSchema, { query: { status, cursor: cursor ?? undefined }, signal });

export const getRefundQuote = (paymentId: string, signal?: AbortSignal) =>
  apiRequest(`/payments/${encodeURIComponent(paymentId)}/refund-quote`, quoteSchema, { signal });

export const requestRefund = (
  body: { payment_id: string; reason_code: string; amount_paise: number | null },
  idempotencyKey: string,
) => apiRequest("/refund-requests", refundSchema, { method: "POST", body, idempotencyKey });

export const approveRefund = (refund: RefundRequest) =>
  apiRequest(`/refund-requests/${encodeURIComponent(refund.id)}/approve`, refundSchema, {
    method: "POST",
    ifMatch: `"${refund.version}"`,
  });

export const rejectRefund = (refund: RefundRequest, reasonCode: string) =>
  apiRequest(`/refund-requests/${encodeURIComponent(refund.id)}/reject`, refundSchema, {
    method: "POST",
    body: { reason_code: reasonCode },
    ifMatch: `"${refund.version}"`,
  });

// --- reconciliation (E19-S08) ----------------------------------------------------------------------------

export const RECONCILIATION_CATEGORIES = [
  "paid_not_booked",
  "booked_not_paid",
  "missing_his_receipt",
  "amount_mismatch",
  "refund_mismatch",
  "settlement_differs",
  "unknown_payment",
] as const;
export type ReconciliationCategory = (typeof RECONCILIATION_CATEGORIES)[number];
export type ReconciliationItemFilter = "open" | "resolved" | "all";

export const reconciliationRunSchema = z.object({
  id: z.string(),
  gateway_account_id: z.string(),
  business_date: z.string(),
  status: z.string(),
  attempts: z.number().int(),
  started_at: instant,
  finished_at: instant.nullable(),
  counts: z.record(z.string(), z.number().int()),
  open_items: z.number().int(),
});
export type ReconciliationRun = z.infer<typeof reconciliationRunSchema>;

export const reconciliationItemSchema = z.object({
  id: z.string(),
  run_id: z.string(),
  business_date: z.string(),
  category: z.string(),
  provider_payment_id: z.string().nullable(),
  expected_paise: paise.nullable(),
  actual_paise: paise.nullable(),
  payment_intent_id: z.string().nullable(),
  appointment_id: z.string().nullable(),
  status: z.string(),
  owner_staff_user_id: z.string().nullable(),
  resolution_note: z.string().nullable(),
  resolved_at: instant.nullable(),
  created_at: instant,
  aged: z.boolean(),
  version: z.number().int(),
});
export type ReconciliationItem = z.infer<typeof reconciliationItemSchema>;

const runPageSchema = z.object({ items: z.array(reconciliationRunSchema), next_cursor: z.string().nullable() });
const itemPageSchema = z.object({ items: z.array(reconciliationItemSchema), next_cursor: z.string().nullable() });

export const getReconciliationRuns = (cursor: string | null, signal?: AbortSignal) =>
  apiRequest("/reconciliation/runs", runPageSchema, { query: { cursor: cursor ?? undefined }, signal });

export const getReconciliationItems = (
  runId: string,
  status: ReconciliationItemFilter,
  category: ReconciliationCategory | null,
  cursor: string | null,
  signal?: AbortSignal,
) =>
  apiRequest(`/reconciliation/runs/${encodeURIComponent(runId)}/items`, itemPageSchema, {
    query: { status, category: category ?? undefined, cursor: cursor ?? undefined },
    signal,
  });

export const resolveReconciliationItem = (item: ReconciliationItem, ownerStaffUserId: string, note: string) =>
  apiRequest(`/reconciliation/items/${encodeURIComponent(item.id)}/resolve`, reconciliationItemSchema, {
    method: "POST",
    body: { owner_staff_user_id: ownerStaffUserId, note },
    ifMatch: `"${item.version}"`,
  });

/** The run's CSV, downloaded by the browser with the staff session cookie. */
export const reconciliationCsvUrl = (runId: string) => buildUrl(`/reconciliation/runs/${encodeURIComponent(runId)}/items.csv`);

/** ₹ with paise only when there are any: 50000 → "₹500", 50050 → "₹500.50". */
export function rupees(amountPaise: number): string {
  const whole = amountPaise % 100 === 0;
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: whole ? 0 : 2,
    maximumFractionDigits: whole ? 0 : 2,
  }).format(amountPaise / 100);
}
