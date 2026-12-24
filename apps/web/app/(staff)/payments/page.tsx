import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { PaymentsPage } from "@/features/payments/payments-page";
import { PaymentsPlanGate } from "@/features/payments/plan-gate";

export const metadata: Metadata = { title: "Payments" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function PaymentsRoute() {
  return (
    <PaymentsPlanGate feature="Payments">
      <PermissionGate anyOf={["payments.read"]}>
        <PaymentsPage />
      </PermissionGate>
    </PaymentsPlanGate>
  );
}
