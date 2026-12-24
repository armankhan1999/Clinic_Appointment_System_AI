import { z } from "zod";

import { apiRequest, apiRequestWithEtag } from "./staff-client";

/*
 * Data rights requests (E02-S04; backend LLD 7.3): the DPO's list with the 90-day clocks, one request with its
 * history, the identity check and the decision. Both changes are saved against the ETag the request was read
 * at (`If-Match`), and a decision needs a sign-in within the last 5 minutes (STEP_UP_REQUIRED).
 */

export const rightsKinds = ["access", "correction", "erasure", "grievance", "nomination", "withdrawal"] as const;
export type RightsKind = (typeof rightsKinds)[number];
export const staffChannels = ["desk", "email", "phone", "post"] as const;
export type StaffChannel = (typeof staffChannels)[number];

const instant = z.string().datetime({ offset: true });

const eventSchema = z.object({ event: z.string(), actor: z.string(), note: z.string().nullable(), created_at: instant });

const holderSchema = z.object({ account_holder_id: z.string(), name: z.string().nullable(), relationship: z.string() });
export type LinkedHolder = z.infer<typeof holderSchema>;

const requestSchema = z.object({
  id: z.string(),
  reference: z.string(),
  kind: z.string(),
  channel: z.string(),
  status: z.string(),
  person_id: z.string().nullable(),
  account_holder_id: z.string().nullable(),
  received_at: instant,
  due_at: instant,
  target_at: instant,
  escalation_level: z.number().int(),
  events: z.array(eventSchema),
  linked_holders: z.array(holderSchema),
});
export type RightsRequest = z.infer<typeof requestSchema>;

const pageSchema = z.object({
  items: z.array(requestSchema),
  page: z.number().int(),
  page_size: z.number().int(),
  total: z.number().int(),
  server_time: instant,
});
export type RightsPage = z.infer<typeof pageSchema>;

export const rightsKeys = {
  all: ["rights"] as const,
  list: (openOnly: boolean, page: number) => ["rights", "list", openOnly, page] as const,
  one: (id: string) => ["rights", "one", id] as const,
};

export const RIGHTS_PAGE_SIZE = 25;

export const getRightsRequests = (openOnly: boolean, page: number, signal?: AbortSignal) =>
  apiRequest("/rights-requests", pageSchema, {
    signal,
    query: { open_only: openOnly, page, page_size: RIGHTS_PAGE_SIZE },
  });

export const getRightsRequest = (id: string, signal?: AbortSignal) =>
  apiRequestWithEtag(`/rights-requests/${encodeURIComponent(id)}`, requestSchema, { signal });

export type RightsIntake = { kind: RightsKind; channel: StaffChannel; person_id: string | null; received_at: string | null };

/** A request received at the desk, by email, phone or post; `idempotencyKey` is one per form. */
export const logRightsRequest = (intake: RightsIntake, idempotencyKey: string) =>
  apiRequest("/rights-requests", requestSchema, { method: "POST", body: intake, idempotencyKey });

/** `accountHolderId`: who asked, when the person has several linked family accounts and the request names none. */
export const verifyRightsIdentity = (id: string, etag: string, accountHolderId: string | null) =>
  apiRequestWithEtag(`/rights-requests/${encodeURIComponent(id)}/verify-identity`, requestSchema, {
    method: "POST",
    body: { account_holder_id: accountHolderId },
    ifMatch: etag,
  });

export type RightsDecision = {
  decision: "approved" | "rejected";
  reason: string | null;
  correction: { person_version: number; full_name: string | null; date_of_birth: string | null } | null;
};

export const decideRightsRequest = (id: string, etag: string, decision: RightsDecision) =>
  apiRequestWithEtag(`/rights-requests/${encodeURIComponent(id)}/decide`, requestSchema, {
    method: "POST",
    body: decision,
    ifMatch: etag,
  });

const DAY_MS = 86_400_000;

/**
 * Whole days left until `due`, on the server's clock (`now` is the device clock moved by the server offset).
 * 0 on the due day; negative once overdue.
 */
export function daysLeft(due: string, now: Date): number {
  return Math.ceil((new Date(due).getTime() - now.getTime()) / DAY_MS);
}

export function deadlineLabel(due: string, now: Date): string {
  const days = daysLeft(due, now);
  if (days < 0) return `Overdue by ${-days} ${-days === 1 ? "day" : "days"}`;
  if (days === 0) return "Due today";
  return `${days} ${days === 1 ? "day" : "days"} left`;
}
