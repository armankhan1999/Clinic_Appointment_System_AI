import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { ProfileClaims } from "@/features/patients/profile-claims";

export const metadata: Metadata = { title: "Profile claims to review" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function ProfileClaimsPage() {
  return (
    <PermissionGate anyOf={["patients.identity.decide"]}>
      <ProfileClaims />
    </PermissionGate>
  );
}
