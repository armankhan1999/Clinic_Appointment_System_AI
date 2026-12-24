import { z } from "zod";

export const RIGHTS_KINDS = ["access", "correction", "erasure", "grievance", "nomination", "withdrawal"] as const;
export type RightsKind = (typeof RIGHTS_KINDS)[number];

/** One request as the patient API answers it (`PatientRightsOut` in clinic/compliance/api/patient.py). */
export const rightsRequestSchema = z.object({
  reference: z.string(),
  kind: z.string(),
  status: z.string(),
  received_at: z.string(),
  due_at: z.string(),
});
export type RightsRequest = z.infer<typeof rightsRequestSchema>;

export const rightsListSchema = z.object({ items: z.array(rightsRequestSchema), server_time: z.string() });

/** The day an answer is due, as a date in India (the deadline is a day, not a time of day). */
export const dueDate = (iso: string, locale: string): string =>
  new Intl.DateTimeFormat(`${locale}-IN`, { dateStyle: "long", timeZone: "Asia/Kolkata" }).format(new Date(iso));

export function textFor(map: Record<string, string>, key: string): string {
  return Object.hasOwn(map, key) ? map[key] : key;
}
