import { Chapter, ChapterIntro } from "@/components/chapter";

const MESSAGES = [
  {
    when: "24 hours before",
    sent: "Thursday, 4:00 PM",
    text: "Reminder: your appointment APT-000482 with the cardiologist is on Friday at 4:00 PM.",
    buttons: ["Confirm", "Reschedule", "Cancel"],
  },
  {
    when: "2 hours before",
    sent: "Friday, 2:00 PM",
    text: "Reminder: your appointment with the cardiologist is today at 4:00 PM.",
    buttons: [],
  },
] as const;

export function Reminders() {
  return (
    <Chapter id="reminders" className="pt-24 pb-40 md:pt-28">
      <div className="container-story grid items-center gap-12 lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)]">
        <ChapterIntro id="reminders" title="Reminders before every visit" status="live">
          A reminder goes out the day before, with buttons to confirm, reschedule or cancel, and another two hours
          before with the address. Book less than a day ahead and the first one is skipped, so nobody gets two at
          once.
        </ChapterIntro>

        <div aria-hidden data-scene="reminders" className="mx-auto w-full max-w-md space-y-5">
          {MESSAGES.map((message) => (
            <div
              key={message.when}
              data-reminder
              className="rounded-[var(--radius-panel)] border border-navy/[0.08] bg-white p-5 shadow-[var(--shadow-card)]"
            >
              <div className="flex items-center justify-between text-[0.75rem]">
                <span className="rounded-full bg-violet-soft px-2.5 py-0.5 font-medium text-violet-700">{message.when}</span>
                <span className="text-support tabular">{message.sent}</span>
              </div>
              <p className="mt-4 text-[0.9375rem] leading-relaxed">{message.text}</p>
              <p className="text-support mt-1 text-[0.8125rem]">Address: Main OPD, ground floor</p>
              {message.buttons.length ? (
                <div className="mt-4 grid grid-cols-3 gap-2">
                  {message.buttons.map((label) => (
                    <span
                      key={label}
                      className="grid h-9 place-items-center rounded-md border border-navy/10 bg-canvas text-[0.8125rem] font-medium text-navy"
                    >
                      {label}
                    </span>
                  ))}
                </div>
              ) : null}
            </div>
          ))}
        </div>
      </div>
    </Chapter>
  );
}
