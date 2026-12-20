import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { OrganisationPage } from "@/features/organisation/organisation-page";

export const metadata: Metadata = { title: "Branches and departments" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function BranchesAndDepartmentsPage() {
  return (
    <PermissionGate anyOf={["organisation.read"]}>
      <OrganisationPage />
    </PermissionGate>
  );
}
