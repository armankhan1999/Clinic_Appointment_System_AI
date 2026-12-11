import { ArrowRight } from "lucide-react";
import { Fragment, type CSSProperties } from "react";

import { Chapter, Eyebrow } from "@/components/chapter";
import { Bubble } from "@/components/scenes/chat";
import { SlotBoard } from "@/components/scenes/slot-board";
import { StatusLabel } from "@/components/status-label";
import type { SiteEnv } from "@/lib/env";

const HEADLINE = "The front desk that never closes.";

export function Dawn({ env }: { env: SiteEnv }) {
  const words = HEADLINE.split(" ");
  return (
    <Chapter id="dawn" className="overflow-hidden pt-[calc(var(--header-height)+3.5rem)] pb-40 md:pt-[calc(var(--header-height)+5rem)]">
      <div
        aria-hidden
        className="pointer-events-none absolute inset-0 -z-10 bg-[radial-gradient(60%_55%_at_85%_10%,rgb(195_96_179/0.16),transparent_70%),radial-gradient(55%_50%_at_60%_0%,rgb(105_60_244/0.14),transparent_70%)]"
      />
      <div className="container-story grid items-center gap-14 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)] lg:gap-10">
        <div>
          <Eyebrow id="dawn" className="hero-fade [--delay:60ms]" />
          <h1
            id="dawn-title"
            className="mt-6 text-[2.875rem] leading-[0.98] font-normal tracking-[-0.045em] sm:text-[4rem] xl:text-[4.75rem]"
          >
            {words.map((word, i) => (
              <Fragment key={`${word}-${i}`}>
                <span className="hero-word">
                  <span style={{ "--i": i } as CSSProperties}>{word}</span>
                </span>
                {i < words.length - 1 ? " " : null}
              </Fragment>
            ))}
          </h1>
          <p className="hero-fade text-support mt-7 max-w-[34rem] text-[1.125rem] leading-relaxed [--delay:520ms]">
            SlotSense AI is the AI receptionist for hospitals and clinics. Patients book, move and cancel
            appointments in a chat at any hour. Your desk gets a live schedule and steps in only where a person
            is needed.
          </p>
          <div className="hero-fade mt-9 flex flex-wrap items-center gap-3 [--delay:640ms]">
            <a
              href={`mailto:${env.contactEmail}?subject=${encodeURIComponent("SlotSense AI demo")}`}
              data-magnetic
              className="group inline-flex h-12 items-center gap-2 rounded-md bg-navy px-6 text-[0.9375rem] font-medium text-white shadow-[inset_0_1px_0_rgb(255_255_255/0.12),0_14px_28px_-14px_rgb(17_24_61/0.9)] transition-colors duration-150 hover:bg-navy-800"
            >
              Book a demo
              <ArrowRight aria-hidden className="size-4 transition-transform duration-200 group-hover:translate-x-0.5" />
            </a>
            <a
              href="#booking"
              className="inline-flex h-12 items-center rounded-md border border-navy/15 bg-white/70 px-6 text-[0.9375rem] font-medium backdrop-blur transition-colors duration-150 hover:border-navy/30 hover:bg-white"
            >
              See how a booking works
            </a>
          </div>
          <ul className="hero-fade text-support mt-8 flex flex-wrap gap-x-6 gap-y-2 text-[0.875rem] [--delay:760ms]">
            <li className="flex items-center gap-2">
              <StatusLabel status="live" /> Booking on Telegram
            </li>
            <li className="flex items-center gap-2">
              <StatusLabel status="roadmap" /> WhatsApp and phone calls
            </li>
          </ul>
        </div>

        <div aria-hidden className="relative">
          <div className="hero-fade rounded-[var(--radius-stage)] bg-navy-deep p-5 text-white shadow-[var(--shadow-stage)] [--delay:300ms] sm:p-7">
            <div className="mb-5 flex items-center justify-between text-[0.75rem] text-mist">
              <span className="font-heading text-[0.9375rem] text-white">Tomorrow, morning OPD</span>
              <span className="flex items-center gap-2">
                <span className="pulse-dot size-2 rounded-full bg-teal" />
                Taking bookings
              </span>
            </div>
            <SlotBoard animateIn />
          </div>
          <div className="hero-fade absolute -top-16 left-3 w-[min(20rem,78%)] [--delay:1300ms] sm:-top-12 sm:-left-8">
            <Bubble from="patient">Hi, I need a cardiology appointment tomorrow morning.</Bubble>
          </div>
          <div className="hero-fade absolute -right-2 -bottom-8 w-[min(19rem,80%)] [--delay:1700ms] sm:-right-6">
            <Bubble from="assistant">Booked for 10:30 AM. Your reference is APT-000482.</Bubble>
          </div>
        </div>
      </div>
    </Chapter>
  );
}
