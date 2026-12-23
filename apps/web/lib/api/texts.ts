import { z } from "zod";

import { apiRequest, apiRequestWithEtag } from "./staff-client";

/*
 * A hospital's own wording of the assistant's fixed texts (E10-S05-T02, T05; backend LLD 7.3 `/tenant/texts`).
 * One person proposes, someone else approves (403 SEGREGATION_OF_DUTIES for the author). Approval sends the
 * draft's version (`If-Match`); a 412 means the draft changed, and the screen reloads it. A wording that drops
 * a placeholder, or a number the emergency text must name, is refused with 422 VALIDATION_ERROR.
 */

const versionSchema = z.object({
  id: z.string(),
  text: z.string(),
  status: z.enum(["draft", "machine_draft", "approved"]),
  by_you: z.boolean(),
  created_at: z.string(),
  version: z.number().int(),
});
export type TextVersion = z.infer<typeof versionSchema>;

const entrySchema = z.object({
  locale: z.string(),
  served: z.string(),
  source: z.enum(["product", "hospital", "english_stand_in"]),
  approved: versionSchema.nullable(),
  draft: versionSchema.nullable(),
});
export type TextEntry = z.infer<typeof entrySchema>;

export const fixedTextSchema = z.object({
  key: z.string(),
  english: entrySchema,
  translation: entrySchema.nullable(),
  stand_in: z.boolean(),
});
export type FixedText = z.infer<typeof fixedTextSchema>;

const textsSchema = z.object({ items: z.array(fixedTextSchema) });

const approvedSchema = z.object({
  item: fixedTextSchema,
  machine_drafts: z.record(z.string(), z.enum(["drafted", "unavailable", "skipped"])),
});
export type ApprovedText = z.infer<typeof approvedSchema>;

/** The languages a hospital can word its texts in; English is always one of them. */
export type TextLocale = "en" | "hi" | "mr" | "ta" | "te" | "bn" | "kn" | "gu";

export const textKeys = {
  all: ["fixed-texts"] as const,
  list: (locale: TextLocale) => ["fixed-texts", locale] as const,
};

/** Each text in English, side by side with its wording in `locale`. */
export const getFixedTexts = (locale: TextLocale, signal?: AbortSignal) =>
  apiRequest("/tenant/texts", textsSchema, { query: { locale }, signal });

/** Saves a draft; patients keep getting the approved wording until someone else approves it. */
export const proposeFixedText = (key: string, locale: TextLocale, text: string, idempotencyKey: string) =>
  apiRequest("/tenant/texts", fixedTextSchema, {
    method: "POST",
    body: { key, locale, text },
    idempotencyKey,
  });

/** Approving an English text retires its translations and asks for a machine draft in each other language. */
export const approveFixedText = (draft: TextVersion) =>
  apiRequestWithEtag(`/tenant/texts/${encodeURIComponent(draft.id)}/approve`, approvedSchema, {
    method: "POST",
    ifMatch: `"${draft.version}"`,
  });
