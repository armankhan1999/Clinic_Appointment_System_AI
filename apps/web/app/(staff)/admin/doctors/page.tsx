import type { Metadata } from "next";

import { DoctorsList } from "@/features/admin/doctors/doctors-list";
import { ProfileFieldsPanel } from "@/features/admin/doctors/profile-fields-panel";

export const metadata: Metadata = { title: "Doctors and hours" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function DoctorsPage() {
  return (
    <div className="space-y-6">
      <DoctorsList />
      <ProfileFieldsPanel />
    </div>
  );
}
