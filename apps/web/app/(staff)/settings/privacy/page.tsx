import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { PrivacySettingsPage } from "@/features/privacy/privacy-settings";

export const metadata: Metadata = { title: "Privacy settings" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function PrivacySettingsRoute() {
  return (
    <PermissionGate anyOf={["privacy_contacts.manage", "retention.manage", "consent_notices.manage"]}>
      <PrivacySettingsPage />
    </PermissionGate>
  );
}
