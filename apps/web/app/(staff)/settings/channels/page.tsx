import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { ChannelsPage } from "@/features/channels/channels-page";

export const metadata: Metadata = { title: "Messaging channels" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function ChannelsSettingsPage() {
  return (
    <PermissionGate anyOf={["channels.read"]}>
      <ChannelsPage />
    </PermissionGate>
  );
}
