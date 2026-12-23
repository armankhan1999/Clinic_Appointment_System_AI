import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { RefundsPage } from "@/features/payments/refunds-page";

export const metadata: Metadata = { title: "Refunds" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function RefundsRoute() {
  return (
    <PermissionGate anyOf={["refunds.read", "refunds.request"]}>
      <RefundsPage />
    </PermissionGate>
  );
}
