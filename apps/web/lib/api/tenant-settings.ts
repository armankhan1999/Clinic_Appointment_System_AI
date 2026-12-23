import { z } from "zod";

import { apiRequestWithEtag } from "./staff-client";

/*
 * The hospital's settings (backend LLD 7.3 GET/PATCH /tenant/settings): only the parts the screens here use.
 * `profile_fields` lists every doctor profile field; the required ones can never be hidden (E09-S08-AC3).
 */
const tenantSettingsSchema = z.object({
  version: z.number().int(),
  settings: z.record(z.string(), z.object({ value: z.unknown(), source: z.enum(["tenant", "branch"]) })),
  profile_fields: z.array(z.string()),
  required_profile_fields: z.array(z.string()),
});
export type TenantSettings = z.infer<typeof tenantSettingsSchema>;

export const getTenantSettings = (signal?: AbortSignal) => apiRequestWithEtag("/tenant/settings", tenantSettingsSchema, { signal });

/** The fields patients see on profiles, cards and assistant answers; the list replaces the whole setting. */
export const updateVisibleProfileFields = (fields: string[], etag: string) =>
  apiRequestWithEtag("/tenant/settings", tenantSettingsSchema, {
    method: "PATCH",
    body: { profiles: { visible_fields: fields } },
    ifMatch: etag,
  });

export const visibleProfileFields = (settings: TenantSettings): string[] => {
  const value = settings.settings["profiles.visible_fields"]?.value;
  return Array.isArray(value) ? value.filter((name): name is string => typeof name === "string") : settings.profile_fields;
};
