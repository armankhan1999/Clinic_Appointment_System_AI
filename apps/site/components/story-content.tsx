import { Booking } from "@/components/chapters/booking";
import { Changes } from "@/components/chapters/changes";
import { Dawn } from "@/components/chapters/dawn";
import { Desk } from "@/components/chapters/desk";
import { Handoff } from "@/components/chapters/handoff";
import { Night } from "@/components/chapters/night";
import { Platform } from "@/components/chapters/platform";
import { Queue } from "@/components/chapters/queue";
import { Reminders } from "@/components/chapters/reminders";
import type { SiteEnv } from "@/lib/env";

/** The whole day, in chapter order (lib/story.ts). Server-rendered and complete without JavaScript. */
export function StoryContent({ env }: { env: SiteEnv }) {
  return (
    <>
      <Dawn env={env} />
      <Queue />
      <Booking />
      <Changes />
      <Reminders />
      <Handoff />
      <Desk />
      <Platform />
      <Night env={env} />
    </>
  );
}
