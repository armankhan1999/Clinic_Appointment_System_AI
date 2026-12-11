import type { CSSProperties } from "react";

import { BrandMark } from "@/components/brand";
import { Chapter, ChapterIntro } from "@/components/chapter";
import { StatusLabel, type Availability } from "@/components/status-label";

/* Channels and integrations around the assistant. Names are plain text: no third-party logos. */
const ORBIT: readonly { name: string; status: Availability }[] = [
  { name: "Telegram", status: "live" },
  { name: "WhatsApp", status: "roadmap" },
  { name: "Phone calls", status: "roadmap" },
  { name: "ABHA", status: "roadmap" },
  { name: "HIS / HMIS", status: "roadmap" },
  { name: "UPI payments", status: "roadmap" },
];

const ORBIT_RADIUS_PX = 170;

type Plan = { name: string; audience: string; lead?: string; items: readonly { text: string; status: Availability }[] };

/* Plan scope matches the Phase 2 BRD's SaaS model. Prices are quoted per facility (hospital or branch) per year. */
const PLANS: readonly Plan[] = [
  {
    name: "Clinic",
    audience: "For a single clinic or day-care centre.",
    items: [
      { text: "Chat booking, reminders and emergency alerts", status: "live" },
      { text: "Staff dashboard, weekly numbers and activity log", status: "live" },
      { text: "Answers from the clinic's own approved content", status: "live" },
      { text: "WhatsApp front door", status: "roadmap" },
    ],
  },
  {
    name: "Hospital",
    audience: "For a multispecialty hospital.",
    lead: "Everything in Clinic, plus:",
    items: [
      { text: "Departments, contact centre and OPD queue", status: "roadmap" },
      { text: "English, Hindi and the regional language", status: "roadmap" },
      { text: "AI voice receptionist on the hospital's number", status: "roadmap" },
      { text: "UPI-first billing and payments", status: "roadmap" },
    ],
  },
  {
    name: "Hospital chain",
    audience: "For groups running many hospitals or branches.",
    lead: "Everything in Hospital, plus:",
    items: [
      { text: "Multi-hospital and branch administration", status: "roadmap" },
      { text: "Chain analytics and NABH quality indicators", status: "roadmap" },
      { text: "Integration hub for HIS and data sources", status: "roadmap" },
      { text: "Dedicated database and customer-managed keys", status: "roadmap" },
    ],
  },
];

export function Platform() {
  return (
    <Chapter id="platform" className="pt-24 pb-40 md:pt-28">
      <div className="container-story">
        <div className="grid items-center gap-14 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          <ChapterIntro id="platform" title="Built to grow from one clinic to a hospital chain" status="roadmap">
            Each hospital will get its own private workspace, settings, staff roles and branding on a yearly plan.
            New channels and integrations plug into the same assistant as the hospital grows. Today SlotSense AI
            runs one clinic per installation.
          </ChapterIntro>

          <ul aria-label="Channels and integrations" className="flex flex-wrap gap-2 sm:hidden">
            {ORBIT.map((item) => (
              <li
                key={item.name}
                className="flex items-center gap-2 rounded-full border border-white/12 bg-navy-800 py-1.5 pr-2 pl-3.5 text-[0.8125rem]"
              >
                {item.name}
                <StatusLabel status={item.status} />
              </li>
            ))}
          </ul>

          <div aria-hidden className="relative mx-auto hidden h-[26rem] w-full max-w-[34rem] sm:block">
            <div className="absolute top-1/2 left-1/2 size-[340px] -translate-x-1/2 -translate-y-1/2">
              <div className="orbit absolute inset-0 rounded-full border border-dashed border-white/15">
                <span className="absolute top-0 left-1/2 size-2 -translate-x-1/2 -translate-y-1/2 rounded-full bg-lavender shadow-[0_0_12px_rgb(185_168_255/0.9)]" />
              </div>
              <div className="absolute inset-[22%] rounded-full border border-white/[0.07]" />
            </div>
            <div className="absolute inset-0 grid place-items-center">
              <div className="flex flex-col items-center gap-3">
                <BrandMark className="size-16 rounded-2xl" />
                <span className="font-heading text-[1.0625rem] text-white">SlotSense AI</span>
              </div>
            </div>
            {ORBIT.map((item, i) => {
              const angle = (2 * Math.PI * i) / ORBIT.length;
              const style = {
                left: `calc(50% + ${(ORBIT_RADIUS_PX * Math.sin(angle)).toFixed(1)}px)`,
                top: `calc(50% - ${(ORBIT_RADIUS_PX * Math.cos(angle)).toFixed(1)}px)`,
              } as CSSProperties;
              return (
                <span
                  key={item.name}
                  data-orbit-chip
                  style={style}
                  className="absolute flex -translate-x-1/2 -translate-y-1/2 items-center gap-2 rounded-full border border-white/12 bg-navy-800 py-1.5 pr-2 pl-3.5 text-[0.8125rem] whitespace-nowrap text-white shadow-[0_10px_24px_-12px_rgb(0_0_0/0.8)]"
                >
                  {item.name}
                  <StatusLabel status={item.status} />
                </span>
              );
            })}
          </div>
        </div>

        <div className="mt-24">
          <h3 className="font-heading text-[1.75rem] font-normal tracking-[-0.025em]">Plans</h3>
          <p className="text-support mt-2 max-w-xl">
            Priced per hospital or branch, per year. Book a demo for a quote. Each line says whether it ships today or is on
            the roadmap.
          </p>
          <ul data-reveal="stagger" className="mt-8 grid gap-4 lg:grid-cols-3">
            {PLANS.map((plan, i) => (
              <li
                key={plan.name}
                data-spotlight
                className={`flex flex-col rounded-[var(--radius-panel)] border p-6 ${
                  i === 1 ? "border-lavender/40 bg-white/[0.07]" : "border-white/10 bg-white/[0.04]"
                }`}
              >
                <p className="font-heading text-[1.375rem] font-medium">{plan.name}</p>
                <p className="text-support mt-1 text-[0.9375rem]">{plan.audience}</p>
                {plan.lead ? <p className="mt-5 text-[0.8125rem] text-mist">{plan.lead}</p> : <div className="mt-5" />}
                <ul className="mt-3 space-y-3 text-[0.9375rem]">
                  {plan.items.map((item) => (
                    <li key={item.text} className="flex items-start justify-between gap-3">
                      <span>{item.text}</span>
                      <StatusLabel status={item.status} />
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Chapter>
  );
}
