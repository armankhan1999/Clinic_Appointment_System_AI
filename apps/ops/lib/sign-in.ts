import { z } from "zod";

import { apiRequest, operatorSessionSchema, setCsrfToken } from "./ops-client";

/*
 * Operator sign-in with a password and an email code (backend LLD 7.5, D-69). The code and the attempt travel
 * in request bodies only; the session cookie is set by the API and never read here.
 */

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
  const session = await apiRequest("/auth/login/verify", operatorSessionSchema, {
    ...BEFORE_SIGN_IN,
    body: { attempt_id: attemptId, code },
  });
  setCsrfToken(session.csrf_token);
  return session;
}
