import { CircleAlert, MessageSquareText, PhoneCall } from "lucide-react";

import { Chapter, ChapterIntro } from "@/components/chapter";

/* Titles and buttons are the dashboard's own wording (apps/web attention panel). */
const ITEMS = [
  {
    icon: CircleAlert,
    emergency: true,
    title: "Emergency message: contact the patient now",
    detail: "The patient was told to call the emergency number. Received 15:02.",
    action: "Acknowledge",
  },
  {
    icon: MessageSquareText,
    emergency: false,
    title: "Patient asked to talk to a person",
    detail: "Received 15:10.",
    action: "Resolve",
  },
  {
    icon: PhoneCall,
    emergency: false,
    title: "Wants to change an appointment that is too close to change online",
    detail: "Received 15:24.",
    action: "Resolve",
  },
] as const;

export function Handoff() {
  return (
    <Chapter id="handoff" className="pt-24 pb-40 md:pt-28">
      <div className="container-story grid items-center gap-12 lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)]">
        <ChapterIntro id="handoff" title="People step in where it matters" status="live">
          If a message sounds like an emergency, the assistant tells the patient to call the emergency number and
          alerts the desk. Each hospital sets its warning phrases, in any language. When a patient asks for a
          person, or the assistant can&apos;t help, the request lands in the desk&apos;s queue.
        </ChapterIntro>

        <div
          aria-hidden
          data-scene="handoff"
          className="rounded-[var(--radius-stage)] border border-navy/[0.08] bg-white p-5 shadow-[var(--shadow-stage)] sm:p-6"
        >
          <p className="flex items-center gap-2 font-heading text-[1.125rem] font-medium">
            Needs attention
            <span className="rounded-full bg-muted px-2 text-[0.8125rem] tabular">{ITEMS.length}</span>
          </p>
          <ul className="mt-4 space-y-3">
            {ITEMS.map((item) => (
              <li
                key={item.title}
                data-attention-item
                className={`relative flex items-start gap-3 overflow-hidden rounded-xl border p-4 ${
                  item.emergency ? "border-danger-line bg-danger-soft" : "border-navy/[0.08] bg-canvas"
                }`}
              >
                {item.emergency ? <span data-alert-edge className="absolute inset-y-0 left-0 w-1 origin-top bg-danger" /> : null}
                <item.icon className={`mt-0.5 size-5 shrink-0 ${item.emergency ? "text-danger" : "text-violet-700"}`} />
                <div className="min-w-0 flex-1">
                  <p className={`text-[0.875rem] font-medium ${item.emergency ? "text-danger-strong" : ""}`}>{item.title}</p>
                  <p className="text-support mt-0.5 text-[0.8125rem] tabular">{item.detail}</p>
                </div>
                <span className="shrink-0 rounded-md border border-navy/10 bg-white px-3 py-1.5 text-[0.75rem] font-medium">
                  {item.action}
                </span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </Chapter>
  );
}
