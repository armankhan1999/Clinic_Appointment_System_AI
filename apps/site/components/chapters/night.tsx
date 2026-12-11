import { ArrowRight } from "lucide-react";

import { BrandMark, BrandWordmark } from "@/components/brand";
import { Chapter, Eyebrow } from "@/components/chapter";
import type { SiteEnv } from "@/lib/env";
import { CHAPTERS } from "@/lib/story";

export function Night({ env }: { env: SiteEnv }) {
  const demoHref = `mailto:${env.contactEmail}?subject=${encodeURIComponent("SlotSense AI demo")}`;
  return (
    <Chapter id="night" className="overflow-hidden pt-28 pb-10 md:pt-40">
      <div
        aria-hidden
        className="pointer-events-none absolute inset-x-0 bottom-0 -z-10 h-[70%] bg-[radial-gradient(60%_70%_at_20%_100%,rgb(105_60_244/0.45),transparent_70%),radial-gradient(50%_60%_at_85%_100%,rgb(195_96_179/0.35),transparent_70%)]"
      />
      <div className="container-story">
        <Eyebrow id="night" />
        <h2
          id="night-title"
          data-reveal="lines"
          className="mt-6 max-w-4xl text-[2.75rem] leading-[1] font-normal tracking-[-0.045em] sm:text-[4rem] lg:text-[5rem]"
        >
          Lights down. Booking stays on.
        </h2>
        <p data-reveal="fade" className="text-support mt-7 max-w-xl text-[1.125rem] leading-relaxed">
          The assistant keeps answering after the desk goes home, and the morning starts with a schedule that is
          already up to date.
        </p>
        <div data-reveal="fade" className="mt-10 flex flex-wrap gap-3">
          <a
            href={demoHref}
            data-magnetic
            className="group inline-flex h-12 items-center gap-2 rounded-md bg-white px-6 text-[0.9375rem] font-medium text-navy transition-colors duration-150 hover:bg-periwinkle"
          >
            Book a demo
            <ArrowRight aria-hidden className="size-4 transition-transform duration-200 group-hover:translate-x-0.5" />
          </a>
          <a
            href={`${env.appUrl}/login`}
            className="inline-flex h-12 items-center rounded-md border border-white/25 px-6 text-[0.9375rem] font-medium text-white transition-colors duration-150 hover:border-white/50 hover:bg-white/[0.06]"
          >
            Staff sign in
          </a>
        </div>

        <footer className="mt-32 rounded-[var(--radius-stage)] bg-white p-7 text-navy shadow-[0_40px_80px_-40px_rgb(0_0_0/0.7)] sm:p-10" data-tone="light">
          <div className="grid gap-10 md:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1fr)]">
            <div>
              <a href="#dawn" className="inline-flex items-center gap-3 rounded-md">
                <BrandMark />
                <BrandWordmark />
              </a>
              <p className="text-support mt-4 max-w-xs text-[0.9375rem]">
                The AI front desk for hospitals and clinics in India.
              </p>
            </div>
            <nav aria-label="The day, chapter by chapter (footer)">
              <p className="text-[0.8125rem] font-medium">The day</p>
              <ul className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-[0.875rem] md:grid-cols-1">
                {CHAPTERS.map((c) => (
                  <li key={c.id}>
                    <a href={`#${c.id}`} className="text-support hover:text-navy">
                      <span className="tabular">{c.time}</span> {c.label}
                    </a>
                  </li>
                ))}
              </ul>
            </nav>
            <div>
              <p className="text-[0.8125rem] font-medium">Talk to us</p>
              <ul className="mt-3 space-y-2 text-[0.875rem]">
                <li>
                  <a href={demoHref} className="text-support hover:text-navy">
                    Book a demo
                  </a>
                </li>
                <li>
                  <a href={`mailto:${env.contactEmail}`} className="text-support break-all hover:text-navy">
                    {env.contactEmail}
                  </a>
                </li>
                <li>
                  <a href={`${env.appUrl}/login`} className="text-support hover:text-navy">
                    Staff sign in
                  </a>
                </li>
              </ul>
            </div>
          </div>
          <p className="text-support mt-10 border-t border-navy/[0.08] pt-6 text-[0.8125rem]">
            © SlotSense AI. Capabilities marked Roadmap are planned and not yet available.
          </p>
        </footer>
      </div>
    </Chapter>
  );
}
