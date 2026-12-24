"use client";

import type { ReactNode } from "react";

import { NotInPlanState } from "@/components/states";
import { FEATURES, hasFeature } from "@/lib/entitlements";
import { useSession } from "@/lib/session";

/**
 * The estimates and insurance pages need F20 in the hospital's plan (E05-S06-AC1). Without it the page says so
 * instead of asking the API for what it would refuse; the API still checks every request.
 */
export function InsurancePlanGate({ feature, children }: { feature: string; children: ReactNode }) {
  const session = useSession();
  if (session.data && !hasFeature(session.data, FEATURES.insurance)) {
    return <NotInPlanState feature={feature} />;
  }
  return <>{children}</>;
}
