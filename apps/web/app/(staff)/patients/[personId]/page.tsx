import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { PersonRecord } from "@/features/patients/person-record";

export const metadata: Metadata = { title: "Patient" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default async function PersonPage({ params }: { params: Promise<{ personId: string }> }) {
  const { personId } = await params;
  return (
    <PermissionGate anyOf={["patients.read"]}>
      <PersonRecord personId={personId} />
    </PermissionGate>
  );
}
