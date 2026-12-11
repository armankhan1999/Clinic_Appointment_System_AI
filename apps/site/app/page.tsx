import { DayRail } from "@/components/day-rail";
import { SiteHeader } from "@/components/site-header";
import { StoryContent } from "@/components/story-content";
import { StoryMotion } from "@/components/story-motion";
import { siteEnv } from "@/lib/env";

export default function Home() {
  const env = siteEnv();
  return (
    <>
      <a
        href="#story"
        className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-[60] focus:rounded-md focus:bg-white focus:px-4 focus:py-2 focus:text-navy focus:shadow-[var(--shadow-card)]"
      >
        Skip to the story
      </a>
      <SiteHeader env={env} />
      <StoryMotion>
        <DayRail />
        <main id="story">
          <StoryContent env={env} />
        </main>
      </StoryMotion>
    </>
  );
}
