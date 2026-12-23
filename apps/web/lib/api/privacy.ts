import { z } from "zod";

import { isApiError } from "@slotsense/api-client/errors";

import { apiRequest, apiRequestWithEtag } from "./staff-client";

/*
 * Privacy settings (E02-S01; backend LLD 7.3): notice wording per language, retention per data category and the
 * privacy contacts. Retention and contacts are saved with the ETag they were read at (`If-Match`); publishing
 * wording, changing retention and changing the contacts need a sign-in within the last 5 minutes (STEP_UP_REQUIRED).
 */

export const noticeKinds = ["privacy_notice", "consent_text", "recording_notice", "teleconsult_consent", "guardian_consent"] as const;
export type NoticeKind = (typeof noticeKinds)[number];
export type NoticeLocale = "en" | "hi";

const noticeSchema = z.object({
  id: z.string(),
  kind: z.enum(noticeKinds),
  locale: z.enum(["en", "hi"]),
  version_no: z.number().int(),
  status: z.enum(["draft", "published", "retired"]),
  body_text: z.string(),
  published_at: z.string().nullable(),
});
export type NoticeVersion = z.infer<typeof noticeSchema>;

const noticesSchema = z.object({ notices: z.array(noticeSchema) });

export const privacyKeys = {
  notices: ["privacy", "notices"] as const,
  retention: ["privacy", "retention"] as const,
  contacts: ["privacy", "contacts"] as const,
};

export const getNotices = (signal?: AbortSignal) => apiRequest("/consent-notices", noticesSchema, { signal });

/** A draft gets the next version number for its kind and language; `idempotencyKey` is one per form. */
export const draftNotice = (draft: { kind: NoticeKind; locale: NoticeLocale; body_text: string }, idempotencyKey: string) =>
  apiRequest("/consent-notices", noticeSchema, { method: "POST", body: draft, idempotencyKey });

export const publishNotice = (noticeId: string) =>
  apiRequest(`/consent-notices/${encodeURIComponent(noticeId)}/publish`, noticeSchema, { method: "POST" });

const policySchema = z.object({
  data_category: z.string(),
  class_code: z.string(),
  floor_days: z.number().int(),
  default_days: z.number().int().nullable(),
  period_days: z.number().int().nullable(),
  action: z.enum(["delete", "anonymise"]),
  status: z.string(),
});
export type RetentionPolicy = z.infer<typeof policySchema>;
const policiesSchema = z.object({ policies: z.array(policySchema) });

export type RetentionChange = { data_category: string; period_days: number; action: "delete" | "anonymise" };

export const getRetention = (signal?: AbortSignal) => apiRequestWithEtag("/retention-policies", policiesSchema, { signal });

export const updateRetention = (policies: RetentionChange[], etag: string) =>
  apiRequestWithEtag("/retention-policies", policiesSchema, { method: "PUT", body: { policies }, ifMatch: etag });

export const contactRoles = ["dpo", "grievance_officer", "breach_contact"] as const;
export type ContactRole = (typeof contactRoles)[number];

const contactSchema = z.object({
  role: z.enum(contactRoles),
  name: z.string(),
  email: z.string(),
  phone: z.string().nullable(),
  is_public: z.boolean(),
});
export type PrivacyContact = z.infer<typeof contactSchema>;
const contactsSchema = z.object({ contacts: z.array(contactSchema) });

export type ContactInput = { name: string; email: string; phone: string | null; is_public: boolean };

export const getContacts = (signal?: AbortSignal) => apiRequestWithEtag("/privacy-contacts", contactsSchema, { signal });

/** Only the roles given change; a role is replaced, never cleared. */
export const updateContacts = (contacts: Partial<Record<ContactRole, ContactInput>>, etag: string) =>
  apiRequestWithEtag("/privacy-contacts", contactsSchema, { method: "PUT", body: contacts, ifMatch: etag });

/** RETENTION_BELOW_MINIMUM names the category and its floor, so the form can show it on that field. */
export function retentionFloor(error: unknown): { category: string; minimumDays: number } | null {
  if (!isApiError(error) || error.code !== "RETENTION_BELOW_MINIMUM") return null;
  const { data_category: category, minimum_days: minimumDays } = error.details;
  return typeof category === "string" && typeof minimumDays === "number" ? { category, minimumDays } : null;
}
