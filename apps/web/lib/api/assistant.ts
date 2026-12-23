import { z } from "zod";

import { apiRequest, apiRequestNoContent, apiRequestWithEtag } from "./staff-client";

/*
 * The assistant's staff API (E10-S12, P6-S08, E10-S11; backend LLD 7.3): settings, the AI switch, usage and
 * approved answers. Writes send the version they were read at (`If-Match`); a 412 means someone else saved
 * first, and the screen reloads before trying again.
 */

const instant = z.string();
const weekday = z.enum(["mon", "tue", "wed", "thu", "fri", "sat", "sun"]);
export type Weekday = z.infer<typeof weekday>;

export const assistantSettingsSchema = z.object({
  enabled: z.boolean(),
  languages: z.array(z.string()),
  handoff_hours: z.object({
    time_zone: z.string(),
    days: z.array(weekday),
    start: z.string(),
    end: z.string(),
  }),
  emergency_number: z.string(),
  emergency_phrase_count: z.number().int(),
  version: z.number().int(),
});
export type AssistantSettings = z.infer<typeof assistantSettingsSchema>;

export type AssistantSettingsPatch = {
  enabled?: boolean;
  languages?: string[];
  handoff_hours?: { time_zone: string; days: Weekday[]; start: string; end: string };
};

export const getAssistantSettings = (signal?: AbortSignal) =>
  apiRequestWithEtag("/assistant/settings", assistantSettingsSchema, { signal });

export const updateAssistantSettings = (patch: AssistantSettingsPatch, etag: string) =>
  apiRequestWithEtag("/assistant/settings", assistantSettingsSchema, { method: "PATCH", body: patch, ifMatch: etag });

const switchSchema = z.object({ ai_enabled: z.boolean() });
export type AiSwitch = z.infer<typeof switchSchema>;

export const getAiSwitch = (signal?: AbortSignal) => apiRequest("/assistant/kill-switch", switchSchema, { signal });

/** Switching off needs a reason; either way the server asks for a sign-in within the last 5 minutes. */
export const setAiSwitch = (aiEnabled: boolean, reason: string | null) =>
  apiRequest("/assistant/kill-switch", switchSchema, {
    method: "POST",
    body: reason ? { ai_enabled: aiEnabled, reason } : { ai_enabled: aiEnabled },
  });

export const usageRowSchema = z.object({
  day: z.string(),
  channel: z.string(),
  purpose: z.string(),
  calls: z.number().int(),
  tokens_in: z.number().int(),
  tokens_out: z.number().int(),
  conversations: z.number().int(),
  cost_paise: z.number().int(),
});
export type UsageRow = z.infer<typeof usageRowSchema>;

const usageSchema = z.object({
  start: z.string(),
  end: z.string(),
  rows: z.array(usageRowSchema),
  priced: z.boolean(),
});
export type AiUsage = z.infer<typeof usageSchema>;

export const getAiUsage = (from: string, to: string, signal?: AbortSignal) =>
  apiRequest("/assistant/usage", usageSchema, { query: { from, to }, signal });

const draftSchema = z.object({ id: z.string(), text: z.string(), by_you: z.boolean(), created_at: instant });

export const answerSchema = z.object({
  id: z.string(),
  topic: z.string(),
  aliases: z.array(z.string()),
  locale: z.string(),
  branch_id: z.string().nullable(),
  text: z.string(),
  version: z.number().int(),
  updated_at: instant,
  draft: draftSchema.nullable(),
  status: z.enum(["approved", "pending"]),
  pending_change: z
    .object({ topic: z.string().optional(), aliases: z.array(z.string()).optional(), delete: z.boolean().optional() })
    .nullable(),
  proposed_by_you: z.boolean(),
});
export type ApprovedAnswer = z.infer<typeof answerSchema>;

const answersSchema = z.object({ items: z.array(answerSchema) });

export const answerVersionSchema = z.object({
  id: z.string(),
  status: z.enum(["draft", "approved", "retired", "machine_draft"]),
  text: z.string(),
  created_at: instant,
  created_by: z.string().nullable(),
  approved_by: z.string().nullable(),
  approved_at: instant.nullable(),
});
export type AnswerVersion = z.infer<typeof answerVersionSchema>;

const versionsSchema = z.object({ items: z.array(answerVersionSchema) });

const versionTag = (answer: ApprovedAnswer) => `"${answer.version}"`;

export const getApprovedAnswers = (signal?: AbortSignal) => apiRequest("/answers", answersSchema, { signal });

/** Saves the text as a draft; patients keep getting the approved text until someone else approves it. */
export const proposeAnswer = (answer: ApprovedAnswer, text: string) =>
  apiRequestWithEtag(`/answers/${encodeURIComponent(answer.id)}`, answerSchema, {
    method: "PATCH",
    body: { text },
    ifMatch: versionTag(answer),
  });

export const discardAnswerDraft = (answer: ApprovedAnswer) =>
  apiRequestNoContent(`/answers/${encodeURIComponent(answer.id)}/draft`, { method: "DELETE" });

/** Refused with 403 SEGREGATION_OF_DUTIES when the caller wrote the draft. */
export const approveAnswer = (answer: ApprovedAnswer, draftId: string) =>
  apiRequestWithEtag(`/answers/${encodeURIComponent(answer.id)}/approve`, answerSchema, {
    method: "POST",
    body: { draft_id: draftId },
    ifMatch: versionTag(answer),
  });

/** A new answer, or a pending topic, alias or delete change; 403 SEGREGATION_OF_DUTIES for its proposer. */
export const approveAnswerChange = (answer: ApprovedAnswer) =>
  apiRequestNoContent(`/answers/${encodeURIComponent(answer.id)}/approve-change`, {
    method: "POST",
    ifMatch: versionTag(answer),
  });

export const discardAnswerChange = (answer: ApprovedAnswer) =>
  apiRequestNoContent(`/answers/${encodeURIComponent(answer.id)}/change`, { method: "DELETE" });

export const getAnswerVersions = (answerId: string, signal?: AbortSignal) =>
  apiRequest(`/answers/${encodeURIComponent(answerId)}/versions`, versionsSchema, { signal });
