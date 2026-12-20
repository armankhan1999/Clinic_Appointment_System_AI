import { createApiClient } from "@slotsense/api-client/client";
import { z } from "zod";

import { API_PREFIX } from "@/lib/api-prefix";

/** GET /session (`SessionOut` in clinic/identity/api/patient.py): what a write needs, its CSRF token. */
const sessionSchema = z.object({ csrf_token: z.string().min(1), phone_last4: z.string().nullable() });

/** The browser's client of the patient API. The session cookie is HttpOnly; the CSRF token is kept in memory only. */
export const patientApi = createApiClient({
  basePath: API_PREFIX,
  sessionSchema,
  identityOf: (session) => session.phone_last4 ?? "",
  sessionPath: "/session",
});
