import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { KnowledgeDocumentsPage } from "@/features/knowledge/documents-register";

export const metadata: Metadata = { title: "Knowledge documents" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function KnowledgeDocumentsRoute() {
  return (
    <PermissionGate anyOf={["knowledge.read"]}>
      <KnowledgeDocumentsPage />
    </PermissionGate>
  );
}
