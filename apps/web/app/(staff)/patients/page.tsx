import type { Metadata } from "next";

import { FamilyPanel } from "@/features/patients/family-panel";

export const metadata: Metadata = { title: "Patients and families" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function PatientsPage() {
  return <FamilyPanel />;
}
