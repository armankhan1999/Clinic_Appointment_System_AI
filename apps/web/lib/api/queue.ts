import { z } from "zod";

import { apiRequest } from "./staff-client";

/*
 * The OPD queue (backend LLD 7.3; E13-S01, E13-S02): check a booked patient in, issue a walk-in token, read a
 * doctor's day (waiting in call order, with the doctor, the recall list) and the doctor's desk actions. A second
 * check-in of the same visit answers with the same token; a repeated call-next key answers the first token.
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

const queueEntrySchema = z.object({
  position: z.number().int(),
  token: queueTokenSchema,
  patient_name: z.string().nullable(),
  booked_at: z.string().nullable(),
});
export type QueueEntry = z.infer<typeof queueEntrySchema>;

const queueSchema = z.object({
  items: z.array(queueEntrySchema),
  with_doctor: z.array(queueEntrySchema),
  recall: z.array(queueEntrySchema),
});
export type QueueBoard = z.infer<typeof queueSchema>;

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

export const callNextToken = (doctorId: string, branchId: string, idempotencyKey: string) =>
  apiRequest(`/queue/doctors/${encodeURIComponent(doctorId)}/call-next`, queueTokenSchema, {
    method: "POST",
    body: { branch_id: branchId },
    idempotencyKey,
  });

export const startConsultation = (tokenId: string, idempotencyKey: string) =>
  apiRequest(`/queue/tokens/${encodeURIComponent(tokenId)}/start`, queueTokenSchema, { method: "POST", idempotencyKey });

export type DeskAction = "skip" | "recall" | "done" | "left";

export const setTokenStatus = (tokenId: string, action: DeskAction, idempotencyKey: string) =>
  apiRequest(`/queue/tokens/${encodeURIComponent(tokenId)}/status`, queueTokenSchema, {
    method: "POST",
    body: { action },
    idempotencyKey,
  });
