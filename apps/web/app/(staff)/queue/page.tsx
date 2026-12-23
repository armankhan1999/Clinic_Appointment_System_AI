import type { Metadata } from "next";

import { CheckInPage } from "@/features/queue/check-in-page";

export const metadata: Metadata = { title: "OPD check-in" };
// Content appears after the browser confirms the session; see app/(staff)/layout.tsx.
export const instant = false;

export default function QueuePage() {
  return <CheckInPage />;
}
