import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { CasesPage } from "@/features/insurance/cases-page";
import { InsurancePlanGate } from "@/features/insurance/plan-gate";

export const metadata: Metadata = { title: "Cashless insurance" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function InsuranceCasesRoute() {
  return (
    <InsurancePlanGate feature="Cashless insurance">
      <PermissionGate anyOf={["insurance.manage"]}>
        <CasesPage />
      </PermissionGate>
    </InsurancePlanGate>
  );
}
