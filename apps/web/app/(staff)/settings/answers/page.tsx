import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { ApprovedAnswersPage } from "@/features/assistant/approved-answers";

export const metadata: Metadata = { title: "Approved answers" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function AnswersSettingsPage() {
  return (
    <PermissionGate anyOf={["answers.manage"]}>
      <ApprovedAnswersPage />
    </PermissionGate>
  );
}
