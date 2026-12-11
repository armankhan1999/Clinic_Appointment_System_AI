import { CHAPTERS } from "@/lib/story";

/*
 * The day rail: the hour of the story and its chapters. Plain anchor links, so it works without JavaScript;
 * story-motion.tsx drives the clock, marks the active chapter and presses the J/K keycaps.
 * Glass panel, so it stays readable over both light and night chapters.
 */
export function DayRail() {
  return (
    <nav
      aria-label="The day, chapter by chapter"
      data-rail
      data-tone="light"
      className="fixed top-1/2 left-6 z-40 hidden w-[11rem] -translate-y-1/2 rounded-2xl border border-navy/10 bg-white/85 p-4 text-navy shadow-[var(--shadow-card)] backdrop-blur-xl transition-colors duration-500 xl:block on-dark:border-white/10 on-dark:bg-navy-800/80 on-dark:text-white"
    >
      <p aria-hidden data-rail-clock className="font-heading text-[2.25rem] leading-none font-light tracking-[-0.04em] tabular">
        {CHAPTERS[0].time}
      </p>
      <ol className="mt-4 space-y-0.5 border-l border-navy/10 on-dark:border-white/15">
        {CHAPTERS.map((chapter, index) => (
          <li key={chapter.id}>
            <a
              href={`#${chapter.id}`}
              data-rail-link={index}
              className="group relative -ml-px flex flex-col border-l-2 border-transparent py-1 pl-3 text-[0.75rem] transition-colors duration-200 hover:text-navy data-[active=true]:border-violet on-dark:data-[active=true]:border-lavender"
            >
              <span className="text-slate tabular group-data-[active=true]:font-medium group-data-[active=true]:text-violet-700 on-dark:text-mist on-dark:group-data-[active=true]:text-lavender">
                {chapter.time}
              </span>
              <span className="sr-only group-data-[active=true]:not-sr-only group-data-[active=true]:pt-0.5 group-data-[active=true]:text-navy on-dark:group-data-[active=true]:text-white">
                {chapter.label}
              </span>
            </a>
          </li>
        ))}
      </ol>
      <p className="mt-4 flex items-center gap-1.5 text-[0.6875rem] text-slate on-dark:text-mist">
        <kbd data-keycap="k" className="keycap grid size-6 place-items-center rounded-md border border-navy/15 bg-white font-sans text-[0.75rem] text-navy">
          K
        </kbd>
        <kbd data-keycap="j" className="keycap grid size-6 place-items-center rounded-md border border-navy/15 bg-white font-sans text-[0.75rem] text-navy">
          J
        </kbd>
        <span>move through the day</span>
      </p>
    </nav>
  );
}
