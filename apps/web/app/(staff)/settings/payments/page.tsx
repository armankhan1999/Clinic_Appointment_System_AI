import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { PaymentSettingsPage } from "@/features/payments/payment-settings";
import { PaymentsPlanGate } from "@/features/payments/plan-gate";

export const metadata: Metadata = { title: "Payment settings" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function PaymentSettingsRoute() {
  return (
    <PaymentsPlanGate feature="Online payments">
      <PermissionGate anyOf={["payments.gateways.manage", "payments.rules.read"]}>
        <PaymentSettingsPage />
      </PermissionGate>
    </PaymentsPlanGate>
  );
}
