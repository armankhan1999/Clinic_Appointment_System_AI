import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { InsuranceSettingsPage } from "@/features/insurance/insurance-settings";
import { InsurancePlanGate } from "@/features/insurance/plan-gate";

export const metadata: Metadata = { title: "Insurance settings" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function InsuranceSettingsRoute() {
  return (
    <InsurancePlanGate feature="Cost estimates and cashless insurance">
      <PermissionGate anyOf={["payers.read"]}>
        <InsuranceSettingsPage />
      </PermissionGate>
    </InsurancePlanGate>
  );
}
