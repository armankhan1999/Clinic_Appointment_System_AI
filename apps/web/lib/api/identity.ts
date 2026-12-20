import { z } from "zod";

import { apiRequest, apiRequestNoContent, setCsrfToken } from "./staff-client";
import { sessionSchema } from "./schemas";

/*
 * Sign-in with an email code, the hospital of the session, the staff list with roles, and session lists
 * (backend LLD 7.3). Every response is parsed; codes and tokens travel in bodies only.
 */

/* Sign-in (P3-S01, P3-S02) */

export const codeSentSchema = z.object({
  attempt_id: z.string(),
  expires_in_seconds: z.number().int().nonnegative(),
  resend_in_seconds: z.number().int().nonnegative(),
});
export type CodeSent = z.infer<typeof codeSentSchema>;

const BEFORE_SIGN_IN = { method: "POST", csrf: false, redirectOn401: false } as const;

/** Checks the password and mails a code; nobody is signed in yet. */
export const startSignIn = (email: string, password: string) =>
  apiRequest("/auth/login", codeSentSchema, { ...BEFORE_SIGN_IN, body: { email, password } });

export const resendCode = (attemptId: string) =>
  apiRequest("/auth/login/resend", codeSentSchema, { ...BEFORE_SIGN_IN, body: { attempt_id: attemptId } });

export async function finishSignIn(attemptId: string, code: string) {
  const session = await apiRequest("/auth/login/verify", sessionSchema, {
    ...BEFORE_SIGN_IN,
    body: { attempt_id: attemptId, code },
  });
  setCsrfToken(session.csrf_token);
  return session;
}

/** Moves the session to another hospital of the same person; the cookie and the CSRF token change (P2-S02-AC4). */
export async function switchHospital(tenantId: string) {
  const session = await apiRequest("/auth/session/tenant", sessionSchema, { method: "POST", body: { tenant_id: tenantId } });
  setCsrfToken(session.csrf_token);
  return session;
}

/* Invitations (P3-S03) */

export const invitationSchema = z.object({
  hospital: z.string(),
  display_name: z.string(),
  email: z.string(),
  expires_at: z.string(),
});
export type Invitation = z.infer<typeof invitationSchema>;

/** A POST, so the token never becomes part of a URL. */
export const lookAtInvitation = (token: string) =>
  apiRequest("/auth/invitations/look", invitationSchema, { ...BEFORE_SIGN_IN, body: { token } });

export const acceptInvitation = (token: string, password: string) =>
  apiRequestNoContent("/auth/invitations/accept", { ...BEFORE_SIGN_IN, body: { token, password } });

/* Staff and roles (P3-S05) */

export const assignmentSchema = z.object({
  role: z.string(),
  branch_id: z.string().nullable(),
  department_id: z.string().nullable(),
});
export type Assignment = z.infer<typeof assignmentSchema>;

export const staffMemberSchema = z.object({
  id: z.string(),
  display_name: z.string(),
  email: z.string().nullable(),
  username: z.string().nullable(),
  active: z.boolean(),
  roles: z.array(assignmentSchema),
  mfa_factor: z.string().nullable(),
  last_sign_in_at: z.string().nullable(),
  version: z.number().int(),
  invitation_open: z.boolean(),
  /** Whether the signed-in person may change this account; the server decides again on every change. */
  manageable: z.boolean(),
});
export type StaffMember = z.infer<typeof staffMemberSchema>;

const staffPageSchema = z.object({ items: z.array(staffMemberSchema), next_cursor: z.string().nullable() });

export const getStaff = (cursor: string | null, signal?: AbortSignal) =>
  apiRequest("/staff", staffPageSchema, { query: { cursor }, signal });

export const roleOptionSchema = z.object({
  code: z.string(),
  name: z.string(),
  description: z.string(),
  permissions: z.array(z.string()),
  chain: z.boolean(),
  grantable: z.boolean(),
});
export type RoleOption = z.infer<typeof roleOptionSchema>;

export const getRoles = (signal?: AbortSignal) =>
  apiRequest("/roles", z.object({ items: z.array(roleOptionSchema) }), { signal });

const staffPath = (staffId: string, rest = "") => `/staff/${encodeURIComponent(staffId)}${rest}`;

const invitedSchema = z.object({ staff_id: z.string(), expires_at: z.string() });

export const inviteStaff = (input: { email: string; display_name: string; roles: Assignment[] }) =>
  apiRequest("/staff/invitations", invitedSchema, { method: "POST", body: input });

export const inviteAgain = (staffId: string, email: string | null) =>
  apiRequest(staffPath(staffId, "/invitations/resend"), invitedSchema, { method: "POST", body: email ? { email } : {} });

export const resetSecondFactor = (staffId: string) =>
  apiRequest(staffPath(staffId, "/mfa-reset"), staffMemberSchema, { method: "POST" });

export const deactivateStaff = (staffId: string) =>
  apiRequest(staffPath(staffId, "/deactivate"), staffMemberSchema, { method: "POST" });

/* Sessions (P3-S06) */

export const openSessionSchema = z.object({
  id: z.string(),
  device: z.string().nullable(),
  signed_in_at: z.string(),
  last_seen_at: z.string(),
  current: z.boolean(),
});
export type OpenSession = z.infer<typeof openSessionSchema>;

const openSessionsSchema = z.object({ items: z.array(openSessionSchema) });

export const getMySessions = (signal?: AbortSignal) => apiRequest("/auth/sessions", openSessionsSchema, { signal });

export const endMySession = (sessionId: string) =>
  apiRequestNoContent(`/auth/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" });

export const endAllMySessions = () => apiRequestNoContent("/auth/sessions/revoke-all", { method: "POST" });

export const getStaffSessions = (staffId: string, signal?: AbortSignal) =>
  apiRequest(staffPath(staffId, "/sessions"), openSessionsSchema, { signal });

export const endStaffSessions = (staffId: string) => apiRequestNoContent(staffPath(staffId, "/sessions"), { method: "DELETE" });
