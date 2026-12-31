import { createApiClient } from "@slotsense/api-client/client";
import { z } from "zod";

/* The operator session of the operations API (backend LLD 7.5): POST /auth/login/verify and GET /auth/me. */
export const operatorSessionSchema = z.object({
  operator: z.object({ id: z.string(), email: z.string(), display_name: z.string(), role: z.string() }),
  csrf_token: z.string().min(1),
  expires_at: z.string(),
  mfa_at: z.string(),
  idle_timeout_seconds: z.number().int().positive(),
  active_grants: z.array(
    z.object({ id: z.string(), tenant_id: z.string(), scope: z.string(), expires_at: z.string() }),
  ),
});
export type OperatorSession = z.infer<typeof operatorSessionSchema>;

/** The query key of the session, shared by the sign-in form, which fills it, and the session gate. */
export const SESSION_QUERY_KEY = ["session"] as const;

/** The operations console's client. It never shares a session or a CSRF token with the staff API. */
export const {
  apiRequest,
  apiRequestNoContent,
  fetchSession,
  setCsrfToken,
  setSessionChangedHandler,
  setSessionUserSource,
  setUnauthenticatedHandler,
} = createApiClient({
  basePath: "/api/ops/v1",
  sessionSchema: operatorSessionSchema,
  // Any new session counts as someone else's: a write is never repeated for an operator who did not start it.
  identityOf: (session) => session.csrf_token,
});
