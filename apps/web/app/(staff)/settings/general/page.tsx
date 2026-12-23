import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { AssistantSettingsPage } from "@/features/assistant/assistant-settings";

export const metadata: Metadata = { title: "Assistant settings" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function GeneralSettingsPage() {
  return (
    <PermissionGate anyOf={["assistant.settings.manage"]}>
      <AssistantSettingsPage />
    </PermissionGate>
  );
}
