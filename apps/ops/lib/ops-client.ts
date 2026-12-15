import { createApiClient } from "@slotsense/api-client/client";
import { z } from "zod";

/*
 * GET /auth/me of the operations API. LLD 7.5 says it returns the operator, roles, active grants and the CSRF
 * token but names no fields, so only the token every app's session has is required. P3-S08-T03 adds the rest.
 */
const operatorSessionSchema = z.object({ csrf_token: z.string().min(1) });
export type OperatorSession = z.infer<typeof operatorSessionSchema>;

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
