import type { Metadata } from "next";

import { MySessions } from "@/features/account/my-sessions";

export const metadata: Metadata = { title: "Where you're signed in" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function MySessionsPage() {
  return <MySessions />;
}
