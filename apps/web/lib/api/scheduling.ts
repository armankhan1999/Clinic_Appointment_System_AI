import { z } from "zod";

import { apiRequest } from "./staff-client";

/*
 * The earliest free slots of a department across the chain's branches (E01-S08; GET /availability/earliest).
 * Branches outside the caller's roles never come back; the order is the server's neutral rule, kept as sent.
 */

const earliestSlotSchema = z.object({
  doctor_id: z.string(),
  doctor_name: z.string(),
  department_id: z.string().nullable(),
  start: z.string(),
  end: z.string(),
  language_match: z.boolean(),
  bookable: z.boolean(),
  availability_unconfirmed: z.boolean(),
});
export type EarliestSlot = z.infer<typeof earliestSlotSchema>;

const earliestBranchSchema = z.object({
  branch_id: z.string(),
  branch_name: z.string(),
  time_zone: z.string(),
  distance_km: z.number().nullable(),
  availability_unconfirmed: z.boolean(),
  slots: z.array(earliestSlotSchema),
});
export type EarliestBranch = z.infer<typeof earliestBranchSchema>;

export const earliestSchema = z.object({ order_rule: z.string(), branches: z.array(earliestBranchSchema) });

export type EarliestSearch = { departmentId: string; nearBranchId: string | null; language: string | null; days: number };

export const getEarliest = (search: EarliestSearch, signal?: AbortSignal) =>
  apiRequest("/availability/earliest", earliestSchema, {
    query: {
      department_id: search.departmentId,
      near_branch_id: search.nearBranchId ?? undefined,
      language: search.language ?? undefined,
      days: search.days,
      per_branch: 3,
    },
    signal,
  });

/** The calendar day of an instant in a branch's time zone, as YYYY-MM-DD. */
export function dayIn(isoInstant: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(isoInstant));
}

/** "09:30" for an instant in a branch's time zone. */
export function timeIn(isoInstant: string, timeZone: string): string {
  return new Intl.DateTimeFormat("en-IN", { timeZone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(isoInstant));
}
