import { z } from "zod";

import { apiRequest } from "./staff-client";

/*
 * The OPD queue (backend LLD 7.3; E13-S01 to E13-S03): check a booked patient in, issue a walk-in token, read a
 * doctor's day (waiting in call order, with the doctor, the recall list, a running break), the doctor's desk
 * actions, and the front desk's moves: priority override, transfer, pause and resume. A second check-in of the
 * same visit answers with the same token; a repeated call-next, transfer or pause key answers the first result.
 */
export const PRIORITY_REASONS = ["elderly", "disability", "pregnancy", "emergency_referral"] as const;
export type PriorityReason = (typeof PRIORITY_REASONS)[number];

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
  priority_reason: z.enum(PRIORITY_REASONS).nullable(),
  room: z.string().nullable(),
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
  /** UTC end of the doctor's running break; Call next is refused until then. */
  paused_until: z.string().nullable(),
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

/** Moves a waiting token up for a listed reason; the same reason again changes nothing (E13-S03-AC1). */
export const prioritiseToken = (tokenId: string, reason: PriorityReason) =>
  apiRequest(`/queue/tokens/${encodeURIComponent(tokenId)}/priority`, queueTokenSchema, { method: "POST", body: { reason } });

/** The token keeps its label and arrival and joins the other doctor's queue; the patient is told once (AC2). */
export const transferToken = (tokenId: string, doctorId: string, room: string, idempotencyKey: string) =>
  apiRequest(`/queue/tokens/${encodeURIComponent(tokenId)}/transfer`, queueTokenSchema, {
    method: "POST",
    body: { doctor_id: doctorId, room },
    idempotencyKey,
  });

const pauseSchema = z.object({
  doctor_id: z.string(),
  branch_id: z.string(),
  pause_id: z.string().nullable(),
  paused_until: z.string().nullable(),
});
export type QueuePause = z.infer<typeof pauseSchema>;

export const PAUSE_MINUTES = { min: 5, max: 480 } as const;

export const pauseQueue = (doctorId: string, branchId: string, minutes: number, idempotencyKey: string) =>
  apiRequest(`/queue/doctors/${encodeURIComponent(doctorId)}/pause`, pauseSchema, {
    method: "POST",
    body: { branch_id: branchId, minutes },
    idempotencyKey,
  });

export const resumeQueue = (doctorId: string, branchId: string) =>
  apiRequest(`/queue/doctors/${encodeURIComponent(doctorId)}/resume`, pauseSchema, { method: "POST", body: { branch_id: branchId } });
