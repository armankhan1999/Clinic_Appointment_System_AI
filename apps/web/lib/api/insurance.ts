import { isApiError } from "@slotsense/api-client/errors";
import { z } from "zod";

import { apiRequest, buildUrl } from "./staff-client";

/*
 * Payers, the estimate validity and cashless insurance cases (E20-S09, E20-S06; backend LLD 7.3 api-estimates).
 * A case step's time is always the server's: no request here sends one.
 */

const instant = z.string();

const payerItemSchema = z.object({ code: z.string(), name: z.string(), required: z.boolean() });
export type PayerItem = z.infer<typeof payerItemSchema>;

export const PAYER_KINDS = ["insurer", "tpa", "government_scheme", "corporate"] as const;
export type PayerKind = (typeof PAYER_KINDS)[number];

export const payerSchema = z.object({
  id: z.string(),
  code: z.string(),
  name: z.string(),
  kind: z.enum(PAYER_KINDS),
  desk_contact: z.string().nullable(),
  status: z.enum(["active", "inactive"]),
  non_payables: z.array(payerItemSchema),
  checklist: z.array(payerItemSchema),
  version: z.number().int(),
});
export type Payer = z.infer<typeof payerSchema>;

export const validitySchema = z.object({ validity_days: z.number().int(), version: z.number().int() });
export type ValiditySetting = z.infer<typeof validitySchema>;

const clockSchema = z.object({
  started_at: instant,
  stopped_at: instant.nullable(),
  limit_minutes: z.number().int(),
  elapsed_minutes: z.number().int(),
  over: z.boolean(),
});
export type CaseClock = z.infer<typeof clockSchema>;

export const caseSchema = z.object({
  id: z.string(),
  reference: z.string(),
  patient_id: z.string(),
  patient_name: z.string(),
  branch_id: z.string(),
  branch_name: z.string(),
  payer_id: z.string(),
  payer_name: z.string(),
  admission_ref: z.string().nullable(),
  is_emergency: z.boolean(),
  policy_number_last4: z.string().nullable(),
  status: z.string(),
  preauth_clock: clockSchema.nullable(),
  discharge_clock: clockSchema.nullable(),
  discharge_auth_requested_at: instant.nullable(),
  created_at: instant,
  version: z.number().int(),
});
export type InsuranceCase = z.infer<typeof caseSchema>;

const stepSchema = z.object({
  id: z.string(),
  event: z.string(),
  recorded_at: instant,
  source: z.enum(["desk", "his"]),
  actor: z.string(),
  outcome: z.string().nullable(),
  note: z.string().nullable(),
  corrects_event_id: z.string().nullable(),
  reason: z.string().nullable(),
  voided: z.boolean(),
});
export type CaseStep = z.infer<typeof stepSchema>;

export const caseDetailSchema = z.object({ case: caseSchema, checklist: z.array(payerItemSchema), steps: z.array(stepSchema) });
export type CaseDetail = z.infer<typeof caseDetailSchema>;

const casePageSchema = z.object({ items: z.array(caseSchema), next_cursor: z.string().nullable() });

export const insuranceKeys = {
  payers: ["payers"] as const,
  validity: ["insurance-settings"] as const,
  cases: (status: string) => ["insurance-cases", status] as const,
  casesAll: ["insurance-cases"] as const,
  case: (id: string) => ["insurance-case", id] as const,
};

export type PayerChange = {
  name?: string;
  kind?: PayerKind;
  desk_contact?: string;
  status?: "active" | "inactive";
  non_payables?: PayerItem[];
  checklist?: PayerItem[];
};

export const getPayers = (signal?: AbortSignal) => apiRequest("/payers", z.array(payerSchema), { signal });

export const createPayer = (payer: PayerChange & { code: string; name: string; kind: PayerKind }, idempotencyKey: string) =>
  apiRequest("/payers", payerSchema, { method: "POST", body: payer, idempotencyKey });

export const updatePayer = (id: string, change: PayerChange, version: number) =>
  apiRequest(`/payers/${encodeURIComponent(id)}`, payerSchema, { method: "PATCH", body: change, ifMatch: `"${version}"` });

export const getValidity = (signal?: AbortSignal) => apiRequest("/insurance-settings", validitySchema, { signal });

export const saveValidity = (days: number, version: number) =>
  apiRequest("/insurance-settings", validitySchema, { method: "PUT", body: { validity_days: days }, ifMatch: `"${version}"` });

export const getCases = (status: "open" | "all", cursor: string | null, signal?: AbortSignal) =>
  apiRequest("/insurance-cases", casePageSchema, { query: { status, cursor: cursor ?? undefined }, signal });

export const getCase = (id: string, signal?: AbortSignal) =>
  apiRequest(`/insurance-cases/${encodeURIComponent(id)}`, caseDetailSchema, { signal });

export type NewCase = {
  patient_id: string;
  branch_id: string;
  payer_id: string;
  admission_ref?: string;
  is_emergency: boolean;
  policy_number?: string;
};

export const openCase = (body: NewCase, idempotencyKey: string) =>
  apiRequest("/insurance-cases", caseDetailSchema, { method: "POST", body, idempotencyKey });

export type NewStep = {
  event: string;
  outcome?: "approved" | "rejected";
  note?: string;
  corrects_event_id?: string;
  reason?: string;
};

export const recordStep = (caseId: string, step: NewStep, idempotencyKey: string) =>
  apiRequest(`/insurance-cases/${encodeURIComponent(caseId)}/events`, caseDetailSchema, { method: "POST", body: step, idempotencyKey });

export const timelinePdfUrl = (caseId: string) => buildUrl(`/insurance-cases/${encodeURIComponent(caseId)}/timeline.pdf`);

/** The server's field problems as `{ "validity_days": "message" }`; pointers such as "/checklist/2/name" keep their path. */
export function fieldMessages(error: unknown): Record<string, string> {
  if (!isApiError(error)) return {};
  const found: Record<string, string> = {};
  for (const problem of error.fieldProblems) {
    const key = problem.pointer.replace(/^\//, "").replaceAll("/", ".");
    if (key && !(key in found)) found[key] = problem.message;
  }
  return found;
}
