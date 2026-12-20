import { createApiClient } from "@slotsense/api-client/client";

import { sessionSchema } from "./schemas";

/** The staff console's client: the staff API on the dashboard's own origin, with its session from GET /auth/me. */
export const {
  apiRequest,
  apiRequestNoContent,
  apiRequestWithEtag,
  buildUrl,
  fetchSession,
  getCsrfToken,
  setCsrfToken,
  setSessionChangedHandler,
  setSessionUserSource,
  setUnauthenticatedHandler,
} = createApiClient({ basePath: "/api/v1", sessionSchema, identityOf: (session) => session.user.id });
