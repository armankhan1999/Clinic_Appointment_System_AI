import { z } from "zod";

import { apiRequest, apiRequestNoContent } from "./staff-client";

/*
 * Waiting-hall screens (backend LLD 7.3; E13-S04). A branch admin creates a screen for chosen rooms (none: the
 * whole branch), the TV opens the screen's display path and shows a 6-digit code, and the admin types that
 * code here within 10 minutes. The TV's own calls (its code, feed and stream) carry no staff session and live
 * in features/queue/waiting-hall.ts.
 */
export const displaySchema = z.object({
  id: z.string(),
  branch_id: z.string(),
  name: z.string(),
  rooms: z.array(z.string()),
  status: z.enum(["pairing", "active", "revoked"]),
  paired_at: z.string().nullable(),
  last_seen_at: z.string().nullable(),
  display_path: z.string(),
  version: z.number().int(),
});
export type DisplayScreen = z.infer<typeof displaySchema>;

const displayListSchema = z.object({ items: z.array(displaySchema) });

/** A room as the hospital names it, such as "14" or "OPD-3": the server's rule (no dot, at most 20). */
export const ROOM_PATTERN = "[A-Za-z0-9][A-Za-z0-9 /\\-]{0,19}";
export const ROOM_RULE = new RegExp(`^${ROOM_PATTERN}$`);

export const listDisplays = (branchId: string, signal?: AbortSignal) =>
  apiRequest("/display-devices", displayListSchema, { query: { branch_id: branchId }, signal });

export type NewDisplay = { branch_id: string; name: string; rooms: string[] };

export const createDisplay = (input: NewDisplay, idempotencyKey: string) =>
  apiRequest("/display-devices", displaySchema, { method: "POST", body: input, idempotencyKey });

export const pairDisplay = (deviceId: string, code: string) =>
  apiRequest(`/display-devices/${encodeURIComponent(deviceId)}/pair`, displaySchema, { method: "POST", body: { code } });

export const revokeDisplay = (deviceId: string) =>
  apiRequestNoContent(`/display-devices/${encodeURIComponent(deviceId)}`, { method: "DELETE" });

/** The TV's feed: token labels, rooms and states only (E13-S04-AC2). */
export const displayFeedSchema = z.object({
  name: z.string(),
  rooms: z.array(z.string()),
  called: z.array(
    z.object({
      label: z.string(),
      room: z.string().nullable(),
      status: z.enum(["called", "in_consultation"]),
      called_at: z.string().nullable(),
    }),
  ),
  server_time: z.string(),
});
export type DisplayFeed = z.infer<typeof displayFeedSchema>;

export const pairingCodeSchema = z.object({ code: z.string().regex(/^[0-9]{6}$/), expires_at: z.string() });
export type PairingCode = z.infer<typeof pairingCodeSchema>;
