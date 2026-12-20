import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { StaffList } from "@/features/staff/staff-list";

export const metadata: Metadata = { title: "Staff and roles" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function StaffAndRolesPage() {
  return (
    <PermissionGate anyOf={["staff.read"]}>
      <StaffList />
    </PermissionGate>
  );
}
