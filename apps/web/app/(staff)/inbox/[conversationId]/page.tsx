import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { ConversationView } from "@/features/inbox/conversation-view";

export const metadata: Metadata = { title: "Chat" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default async function ConversationPage({ params }: { params: Promise<{ conversationId: string }> }) {
  const { conversationId } = await params;
  return (
    <PermissionGate anyOf={["conversations.read"]}>
      <ConversationView conversationId={conversationId} />
    </PermissionGate>
  );
}
