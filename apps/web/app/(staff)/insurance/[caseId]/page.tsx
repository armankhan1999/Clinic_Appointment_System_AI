import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { CasePage } from "@/features/insurance/case-page";
import { InsurancePlanGate } from "@/features/insurance/plan-gate";

export const metadata: Metadata = { title: "Insurance case" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default async function InsuranceCaseRoute({ params }: { params: Promise<{ caseId: string }> }) {
  const { caseId } = await params;
  return (
    <InsurancePlanGate feature="Cashless insurance">
      <PermissionGate anyOf={["insurance.manage"]}>
        <CasePage caseId={caseId} />
      </PermissionGate>
    </InsurancePlanGate>
  );
}
