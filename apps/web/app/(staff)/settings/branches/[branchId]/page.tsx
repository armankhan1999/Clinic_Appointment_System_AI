import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { BranchDetails } from "@/features/organisation/branch-details";

export const metadata: Metadata = { title: "Branch details" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default async function BranchPage({ params }: { params: Promise<{ branchId: string }> }) {
  const { branchId } = await params;
  return (
    <PermissionGate anyOf={["organisation.read"]}>
      <BranchDetails branchId={branchId} />
    </PermissionGate>
  );
}
