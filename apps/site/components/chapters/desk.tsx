import { CalendarDays, CalendarPlus, ChartColumn, MessageSquareText, ScrollText, Settings, Stethoscope, Users } from "lucide-react";

import { Chapter, ChapterIntro } from "@/components/chapter";
import { BrandMark } from "@/components/brand";

/* A drawing of the real dashboard (apps/web): its navigation labels, day totals and status wording. */
const NAV = [
  { label: "Today", icon: CalendarDays, active: true },
  { label: "Book appointment", icon: CalendarPlus },
  { label: "Doctors and hours", icon: Stethoscope },
  { label: "Clinic answers", icon: MessageSquareText },
  { label: "Weekly numbers", icon: ChartColumn },
  { label: "Activity log", icon: ScrollText },
  { label: "Staff accounts", icon: Users },
  { label: "Clinic settings", icon: Settings },
] as const;

const TOTALS = [
  { label: "Upcoming", value: 18, edge: "bg-status-booked-edge" },
  { label: "Seen", value: 9, edge: "bg-status-completed-edge" },
  { label: "No-shows", value: 1, edge: "bg-status-no-show-edge" },
  { label: "Cancellations", value: 2, edge: "bg-status-cancelled-edge" },
] as const;

const ROWS = [
  { time: "09:00", ref: "APT-000471", status: "Completed", tone: "text-status-completed bg-status-completed-bg" },
  { time: "09:30", ref: "APT-000474", status: "Completed", tone: "text-status-completed bg-status-completed-bg" },
  { time: "10:30", ref: "APT-000482", status: "Booked", tone: "text-status-booked bg-status-booked-bg" },
  { time: "11:30", ref: "APT-000486", status: "Booked", tone: "text-status-booked bg-status-booked-bg" },
] as const;

const FACTS = [
  "Day totals and every doctor's list on one screen, refreshed every 30 seconds.",
  "Walk-in booking, doctors' hours and leave, and the answers the assistant gives.",
  "Weekly numbers and an activity log of every change, with who made it.",
] as const;

export function Desk() {
  return (
    <Chapter id="desk" className="pt-24 pb-40 md:pt-28">
      <div className="container-story">
        <ChapterIntro id="desk" title="The desk sees the whole day" status="live" facts={FACTS}>
          The staff dashboard shows what the assistant did and what needs a person, so the front desk spends its
          time on the patients standing in front of it.
        </ChapterIntro>

        <div aria-hidden data-scene="desk" className="mt-16 [perspective:1600px]">
          <div
            data-tilt
            data-tone="light"
            className="overflow-hidden rounded-[var(--radius-stage)] border border-white/10 bg-canvas text-navy shadow-[0_60px_120px_-50px_rgb(0_0_0/0.8)]"
          >
            <div className="grid min-h-[26rem] md:grid-cols-[13rem_minmax(0,1fr)]">
              <div className="hidden bg-navy-deep bg-[radial-gradient(120%_55%_at_0%_0%,rgb(105_60_244/0.3),transparent_62%)] p-4 text-mist md:block">
                <div className="mb-6 flex items-center gap-2 text-white">
                  <BrandMark className="size-7" />
                  <span className="font-heading text-[0.9375rem]">SlotSense AI</span>
                </div>
                <ul className="space-y-1 text-[0.8125rem]">
                  {NAV.map((item) => (
                    <li
                      key={item.label}
                      className={`relative flex items-center gap-2.5 rounded-lg px-2.5 py-2 ${
                        "active" in item ? "bg-navy-800 text-white" : ""
                      }`}
                    >
                      {"active" in item ? (
                        <span className="absolute inset-y-1.5 left-0 w-[3px] rounded-full bg-[image:var(--gradient-brand)]" />
                      ) : null}
                      <item.icon className="size-4" />
                      {item.label}
                    </li>
                  ))}
                </ul>
              </div>
              <div className="p-5 sm:p-7">
                <div className="flex flex-wrap items-end justify-between gap-3">
                  <div>
                    <p className="font-heading text-[1.625rem] font-medium tracking-[-0.025em]">Today</p>
                    <p className="text-support text-[0.8125rem]">Thursday, all doctors</p>
                  </div>
                  <span className="rounded-md bg-navy px-3.5 py-2 text-[0.8125rem] font-medium text-white">Book appointment</span>
                </div>
                <div className="mt-5 grid grid-cols-2 gap-2.5 lg:grid-cols-4">
                  {TOTALS.map((t) => (
                    <div key={t.label} className="relative overflow-hidden rounded-xl border border-navy/[0.07] bg-white px-4 py-3">
                      <span className={`absolute inset-y-0 left-0 w-1 ${t.edge}`} />
                      <p className="text-support text-[0.75rem]">{t.label}</p>
                      <p className="mt-1 font-heading text-[1.625rem] leading-none tabular">{t.value}</p>
                    </div>
                  ))}
                </div>
                <div className="mt-4 overflow-hidden rounded-xl border border-navy/[0.07] bg-white">
                  <div className="flex items-center justify-between border-b border-navy/[0.07] px-4 py-3">
                    <p className="text-[0.875rem] font-medium">
                      Cardiology <span className="text-support font-normal">OPD</span>
                    </p>
                    <span className="text-support rounded-full bg-muted px-2.5 py-0.5 text-[0.75rem] tabular">4 appointments</span>
                  </div>
                  <ul>
                    {ROWS.map((row) => (
                      <li key={row.ref} className="flex items-center gap-4 border-b border-navy/[0.05] px-4 py-2.5 last:border-b-0">
                        <span className="w-12 font-heading text-[0.9375rem] tabular">{row.time}</span>
                        <span className="text-support flex-1 text-[0.75rem] tabular">{row.ref}</span>
                        <span className={`rounded-full px-2.5 py-0.5 text-[0.75rem] font-medium ${row.tone}`}>{row.status}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </Chapter>
  );
}
