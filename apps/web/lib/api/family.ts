import { z } from "zod";

import { isApiError } from "@slotsense/api-client/errors";

import { apiRequest, apiRequestWithEtag } from "./staff-client";

/*
 * Families at the desk and the hospital's family policy (E06-S09, E06-S10; backend LLD 7.3). A mobile number
 * travels in a POST body only, never in a URL or a query key.
 */

export const RELATIONSHIPS = ["self", "spouse", "child", "parent", "sibling", "grandparent", "other"] as const;
export type Relationship = (typeof RELATIONSHIPS)[number];
export const SEXES = ["female", "male", "other", "undisclosed"] as const;
export type Sex = (typeof SEXES)[number];

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);

export const memberSchema = z.object({
  person_id: z.string(),
  link_id: z.string(),
  full_name: z.string(),
  relationship: z.enum(RELATIONSHIPS),
  date_of_birth: isoDate.nullable(),
  sex: z.string().nullable(),
  can_book: z.boolean(),
  is_guardian: z.boolean(),
});
export type Member = z.infer<typeof memberSchema>;

export const consentTextSchema = z.object({
  notice_version_id: z.string(),
  kind: z.enum(["consent_text", "guardian_consent"]),
  locale: z.string(),
  version_no: z.number().int(),
  body_text: z.string(),
});
export type ConsentText = z.infer<typeof consentTextSchema>;

export const familySchema = z.object({
  members: z.array(memberSchema),
  max_members: z.number().int(),
  room_left: z.number().int(),
  relationships: z.array(
    z.object({ code: z.enum(RELATIONSHIPS), label_en: z.string().nullable(), label_hi: z.string().nullable() }),
  ),
  consent_texts: z.array(consentTextSchema),
  today: isoDate,
});
export type Family = z.infer<typeof familySchema>;

export const searchResultSchema = z.object({
  families: z.array(
    z.object({
      account_holder_id: z.string(),
      phone_last4: z.string(),
      status: z.string(),
      members: z.array(memberSchema),
    }),
  ),
  unlinked: z.array(z.object({ person_id: z.string(), full_name: z.string(), date_of_birth: isoDate.nullable() })),
  /** The number has a record only at a branch of another legal entity (E01-S07-AC5); nothing of it is sent. */
  records_not_shared: z.boolean(),
});
export type SearchResult = z.infer<typeof searchResultSchema>;

/** One appointment of a person; `full` false means another branch: only branch, date and department (E01-S07-AC3). */
export const personAppointmentSchema = z.object({
  branch_id: z.string(),
  branch_name: z.string(),
  date: isoDate,
  department_name: z.string().nullable(),
  full: z.boolean(),
  appointment_id: z.string().nullable(),
  ref: z.string().nullable(),
  start_time: z.string().nullable(),
  status: z.string().nullable(),
  doctor_name: z.string().nullable(),
  consult_mode: z.string().nullable(),
});
export type PersonAppointment = z.infer<typeof personAppointmentSchema>;

export const personSchema = z.object({
  person_id: z.string(),
  full_name: z.string(),
  date_of_birth: isoDate.nullable(),
  sex: z.string().nullable(),
  phone_last4: z.string().nullable(),
  preferred_locale: z.string().nullable(),
  appointments: z.array(personAppointmentSchema),
  next_before: z.string().nullable(),
});
export type Person = z.infer<typeof personSchema>;

export const getPerson = (personId: string, before: string | null, signal?: AbortSignal) =>
  apiRequest(
    `/persons/${encodeURIComponent(personId)}${before ? `?before=${encodeURIComponent(before)}` : ""}`,
    personSchema,
    { signal },
  );

export const consentCodeSchema = z.object({
  challenge_id: z.string(),
  expires_in_seconds: z.number().int(),
  channel: z.string(),
  destination_last4: z.string(),
});
export type ConsentCode = z.infer<typeof consentCodeSchema>;

export const relationshipSettingSchema = z.object({
  code: z.enum(RELATIONSHIPS),
  offered: z.boolean(),
  label_en: z.string().nullable(),
  label_hi: z.string().nullable(),
});
export type RelationshipSetting = z.infer<typeof relationshipSettingSchema>;

export const familySettingsSchema = z.object({
  relationships: z.array(relationshipSettingSchema),
  max_members: z.number().int(),
  accounts_over_limit: z.number().int(),
});
export type FamilySettings = z.infer<typeof familySettingsSchema>;

/** With a branch, only that branch's record group is searched (E01-S07-AC5). */
export const searchByMobile = (mobile: string, branchId?: string) =>
  apiRequest("/persons/search", searchResultSchema, {
    method: "POST",
    body: branchId ? { mobile, branch_id: branchId } : { mobile },
  });

export const getFamily = (holderId: string, signal?: AbortSignal) =>
  apiRequest(`/account-holders/${encodeURIComponent(holderId)}/persons`, familySchema, { signal });

export const sendConsentCode = (holderId: string) =>
  apiRequest(`/account-holders/${encodeURIComponent(holderId)}/consent-codes`, consentCodeSchema, {
    method: "POST",
  });

export type NewMember = {
  full_name: string;
  date_of_birth: string;
  sex: Sex;
  relationship: Relationship;
  notice_version_id: string;
};

export type DeskConsent =
  | { consent_method: "verbal"; verbal_consent_recorded: true }
  | { consent_method: "otp"; challenge_id: string; code: string };

/**
 * `idempotencyKey` is made once per filled-in form, so a retry after a lost answer never adds the person twice.
 */
export const addMember = (holderId: string, member: NewMember, consent: DeskConsent, idempotencyKey: string) =>
  apiRequest(`/account-holders/${encodeURIComponent(holderId)}/persons`, memberSchema, {
    method: "POST",
    body: { ...member, ...consent },
    idempotencyKey,
  });

export const getFamilySettings = (signal?: AbortSignal) =>
  apiRequestWithEtag("/tenant/settings/family", familySettingsSchema, { signal });

export type FamilySettingsChange = {
  max_members?: number;
  relationships?: { code: Relationship; offered: boolean; label_en: string | null; label_hi: string | null }[];
};

export const updateFamilySettings = (change: FamilySettingsChange, etag: string) =>
  apiRequestWithEtag("/tenant/settings/family", familySettingsSchema, {
    method: "PATCH",
    body: change,
    ifMatch: etag,
  });

/** A new key for each filled-in form: 8 to 128 letters, digits, '-' or '_' (backend LLD 7.2). */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

/** The existing member a 409 MEMBER_EXISTS names (E06-S02-AC3). */
export function existingMemberId(error: unknown): string | null {
  if (!isApiError(error) || error.code !== "MEMBER_EXISTS") return null;
  const id = error.details.member_id;
  return typeof id === "string" ? id : null;
}

/** The hospital's member limit when a 409 PLAN_LIMIT_REACHED is about family members (E06-S02-AC4). */
export function familyLimit(error: unknown): number | null {
  if (!isApiError(error) || error.code !== "PLAN_LIMIT_REACHED" || error.details.reason !== "family_members") return null;
  const limit = error.details.limit;
  return typeof limit === "number" ? limit : null;
}

/** A date of birth a caregiver asked for after the holder's code, waiting for the front desk (E06-S08-AC3). */
export const changeRequestSchema = z.object({
  change_request_id: z.string(),
  person_id: z.string(),
  person_name: z.string(),
  field: z.literal("date_of_birth"),
  /** The stored date when the caregiver asked, and now: approval is refused when they differ. */
  old_value: isoDate.nullable(),
  current_value: isoDate.nullable(),
  requested_value: isoDate,
  holder_phone_last4: z.string().nullable(),
  requested_at: z.string(),
  status: z.enum(["pending", "approved", "rejected"]),
});
export type ChangeRequest = z.infer<typeof changeRequestSchema>;

const changeRequestPageSchema = z.object({
  items: z.array(changeRequestSchema),
  next_cursor: z.string().nullable(),
  /** Per request id, the If-Match of its approve or reject. */
  etags: z.record(z.string(), z.string()),
});
export type ChangeRequestPage = z.infer<typeof changeRequestPageSchema>;

export const getChangeRequests = (cursor: string | null, signal?: AbortSignal) =>
  apiRequest(`/patient-change-requests?status=pending${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`, changeRequestPageSchema, {
    signal,
  });

/** 412 when someone decided or the caregiver asked again meanwhile; 409 when it is already decided. */
export const decideChangeRequest = (id: string, etag: string, decision: { approve: true } | { reason: string }) =>
  apiRequestWithEtag(
    `/patient-change-requests/${encodeURIComponent(id)}/${"approve" in decision ? "approve" : "reject"}`,
    changeRequestSchema,
    "approve" in decision ? { method: "POST", ifMatch: etag } : { method: "POST", body: { reason: decision.reason }, ifMatch: etag },
  );
