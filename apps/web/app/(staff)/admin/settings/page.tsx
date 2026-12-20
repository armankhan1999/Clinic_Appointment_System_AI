import type { Metadata } from "next";

import { FamilySettingsSection } from "@/features/admin/settings/family-settings";
import { SettingsPageView } from "@/features/admin/settings/settings-form";

export const metadata: Metadata = { title: "Clinic settings" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function SettingsPage() {
  return (
    <div className="space-y-8">
      <SettingsPageView />
      <FamilySettingsSection />
    </div>
  );
}
