import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { FixedTextsPage } from "@/features/settings/translations/fixed-texts";

export const metadata: Metadata = { title: "Assistant texts and translations" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function TranslationsSettingsPage() {
  return (
    <PermissionGate anyOf={["tenant.texts.read"]}>
      <FixedTextsPage />
    </PermissionGate>
  );
}
