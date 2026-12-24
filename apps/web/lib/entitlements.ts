import { isApiError } from "@slotsense/api-client/errors";

import type { Session } from "@/lib/api/schemas";

/** Plan switch codes the console gates on (platform `features`); each route checks its own again (P2-S07-AC1). */
export const FEATURES = {
  chain: "F1.chain",
  departments: "F1.departments",
  queue: "F13",
  payments: "F19",
  insurance: "F20",
} as const;

/** True when the hospital's plan includes `feature` and nobody switched it off, as the session lists it. */
export function hasFeature(session: Pick<Session, "entitlements">, feature: string): boolean {
  return session.entitlements.includes(feature);
}

/**
 * True for a 403 FEATURE_NOT_IN_PLAN the plan decided. `confirmed: false` means an outage decided it (the
 * hospital may well have the feature), so that one stays an ordinary error with its retry.
 */
export function isNotInPlan(error: unknown): boolean {
  return isApiError(error) && error.code === "FEATURE_NOT_IN_PLAN" && error.details.confirmed !== false;
}
