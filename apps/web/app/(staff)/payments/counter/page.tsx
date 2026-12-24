import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { CounterPage } from "@/features/payments/counter-page";
import { PaymentsPlanGate } from "@/features/payments/plan-gate";

export const metadata: Metadata = { title: "Counter" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function CounterRoute() {
  return (
    <PaymentsPlanGate feature="The payment counter">
      <PermissionGate anyOf={["payments.counter"]}>
        <CounterPage />
      </PermissionGate>
    </PaymentsPlanGate>
  );
}
