import type { Metadata } from "next";

import { PermissionGate } from "@/components/gates";
import { InboxList } from "@/features/inbox/inbox-list";

export const metadata: Metadata = { title: "Inbox" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function InboxPage() {
  return (
    <PermissionGate anyOf={["conversations.read"]}>
      <InboxList />
    </PermissionGate>
  );
}
