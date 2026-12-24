import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { ReconciliationPage } from "@/features/payments/reconciliation-page";
import { PaymentsPlanGate } from "@/features/payments/plan-gate";

export const metadata: Metadata = { title: "Reconciliation" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function ReconciliationRoute() {
  return (
    <PaymentsPlanGate feature="Payment reconciliation">
      <PermissionGate anyOf={["reconciliation.manage"]}>
        <ReconciliationPage />
      </PermissionGate>
    </PaymentsPlanGate>
  );
}
