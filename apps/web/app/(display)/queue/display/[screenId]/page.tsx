import type { Metadata } from "next";

import { WaitingHallScreen } from "@/features/queue/waiting-hall-screen";

export const metadata: Metadata = { title: "Waiting hall" };
// The TV's state comes from the browser (its device cookie and the live feed), never from a prerendered shell.
export const instant = false;

/** A waiting-hall TV (E13-S04): no staff session; proxy.ts lets this path through without one. */
export default async function WaitingHallPage({ params }: { params: Promise<{ screenId: string }> }) {
  const { screenId } = await params;
  return <WaitingHallScreen screenId={screenId} />;
}
