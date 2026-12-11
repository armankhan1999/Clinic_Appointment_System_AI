import type { CSSProperties, ReactNode } from "react";

import { StatusLabel, type Availability } from "@/components/status-label";
import { chapterById, nextSky, type ChapterId } from "@/lib/story";

/** One time of day. Its sky tone, seam and text colours come from lib/story.ts. */
export function Chapter({
  id,
  className = "",
  children,
}: {
  id: ChapterId;
  className?: string;
  children: ReactNode;
}) {
  const chapter = chapterById(id);
  const style = { "--tone": `var(${chapter.sky})`, "--next-tone": `var(${nextSky(id)})` } as CSSProperties;
  return (
    <section
      id={chapter.id}
      data-chapter={chapter.id}
      data-tone={chapter.tone}
      aria-labelledby={`${chapter.id}-title`}
      tabIndex={-1}
      style={style}
      className={`chapter ${className}`}
    >
      {children}
    </section>
  );
}

/** "09:30  A message becomes a booking": the time is the chapter's place in the day. */
export function Eyebrow({ id, className = "" }: { id: ChapterId; className?: string }) {
  const chapter = chapterById(id);
  return (
    <p className={`flex items-baseline gap-3 text-[0.8125rem] font-medium ${className}`}>
      <time className="eyebrow-time font-heading text-[0.9375rem] tabular">{chapter.time}</time>
      <span className="text-support">{chapter.label}</span>
    </p>
  );
}

export function ChapterIntro({
  id,
  title,
  status,
  children,
  facts,
}: {
  id: ChapterId;
  title: string;
  status: Availability;
  children: ReactNode;
  facts?: readonly string[];
}) {
  return (
    <div className="max-w-xl">
      <Eyebrow id={id} />
      <h2
        id={`${id}-title`}
        data-reveal="lines"
        className="mt-5 text-[2.25rem] leading-[1.04] font-normal tracking-[-0.035em] sm:text-[2.75rem] lg:text-[3.25rem]"
      >
        {title}
      </h2>
      <div className="mt-5 flex items-center gap-3">
        <StatusLabel status={status} />
      </div>
      <div data-reveal="fade" className="text-support mt-5 text-[1.0625rem] leading-relaxed">
        {children}
      </div>
      {facts?.length ? (
        <ul data-reveal="stagger" className="mt-7 space-y-3 text-[0.9375rem]">
          {facts.map((fact) => (
            <li key={fact} className="flex gap-3">
              <span aria-hidden className="mt-[0.55em] h-px w-4 shrink-0 bg-current opacity-40" />
              <span>{fact}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/** Navy or glass panel holding a chapter's illustration. Decorative scenes are aria-hidden by the caller. */
export function Stage({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <div
      className={`relative rounded-[var(--radius-stage)] bg-navy-deep p-4 text-white shadow-[var(--shadow-stage)] sm:p-6 ${className}`}
    >
      {children}
    </div>
  );
}
