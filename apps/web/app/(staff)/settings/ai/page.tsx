import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { AiControlsPage } from "@/features/assistant/ai-controls";

export const metadata: Metadata = { title: "AI switch and usage" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function AiSettingsPage() {
  return (
    <PermissionGate anyOf={["assistant.settings.manage", "assistant.usage.read"]}>
      <AiControlsPage />
    </PermissionGate>
  );
}
