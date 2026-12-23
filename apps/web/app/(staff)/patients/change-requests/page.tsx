import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { ChangeRequests } from "@/features/patients/change-requests";

export const metadata: Metadata = { title: "Date-of-birth changes to check" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function ChangeRequestsPage() {
  return (
    <PermissionGate anyOf={["patients.identity.decide"]}>
      <ChangeRequests />
    </PermissionGate>
  );
}
