import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { RightsDesk } from "@/features/privacy/rights-desk";

export const metadata: Metadata = { title: "Data rights requests" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function RightsDeskRoute() {
  return (
    <PermissionGate anyOf={["rights_requests.manage"]}>
      <RightsDesk />
    </PermissionGate>
  );
}
