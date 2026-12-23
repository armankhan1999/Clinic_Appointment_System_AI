import { z } from "zod";

import { apiRequest } from "./staff-client";

/*
 * The OPD queue (backend LLD 7.3; E13-S01): check a booked patient in, issue a walk-in token, read a doctor's
 * waiting tokens in call order. A second check-in of the same visit answers with the same token.
 */
export const queueTokenSchema = z.object({
  token_id: z.string(),
  label: z.string(),
  kind: z.enum(["appointment", "walk_in", "priority"]),
  status: z.string(),
  doctor_id: z.string().nullable(),
  branch_id: z.string(),
  appointment_id: z.string().nullable(),
  service_date: z.string(),
  arrived_opd_at: z.string(),
  version: z.number().int(),
});
export type QueueToken = z.infer<typeof queueTokenSchema>;

const queueSchema = z.object({
  items: z.array(
    z.object({
      position: z.number().int(),
      token: queueTokenSchema,
      patient_name: z.string().nullable(),
      booked_at: z.string().nullable(),
    }),
  ),
});
export type QueueEntry = z.infer<typeof queueSchema>["items"][number];

/** `identifiersConfirmed`: the desk read back the patient's full name and date of birth (E13-S01-AC4). */
export const arriveAppointment = (appointmentId: string, identifiersConfirmed: boolean) =>
  apiRequest(`/appointments/${encodeURIComponent(appointmentId)}/arrive`, queueTokenSchema, {
    method: "POST",
    body: { identifiers_confirmed: identifiersConfirmed },
  });

export type WalkIn = { patient_id: string; doctor_id: string; branch_id: string; identifiers_confirmed: boolean };

export const issueWalkInToken = (input: WalkIn, idempotencyKey: string) =>
  apiRequest("/queue/tokens", queueTokenSchema, { method: "POST", body: input, idempotencyKey });

export const getQueue = (branchId: string, doctorId: string, signal?: AbortSignal) =>
  apiRequest("/queue", queueSchema, { query: { branch_id: branchId, doctor_id: doctorId }, signal });
