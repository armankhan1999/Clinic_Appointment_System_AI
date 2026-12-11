import { Chapter, ChapterIntro, Stage } from "@/components/chapter";
import { Bubble } from "@/components/scenes/chat";

const DAYS = [
  { day: "Tomorrow", slots: ["10:00", "10:30", "11:00"], from: "10:30" },
  { day: "Friday", slots: ["15:30", "16:00", "16:30"], to: "16:00" },
] as const;

export function Changes() {
  return (
    <Chapter id="changes" className="pt-24 pb-40 md:pt-28">
      <div className="container-story grid items-center gap-12 lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)]">
        <ChapterIntro id="changes" title="Plans change. The schedule keeps up." status="live">
          Patients move or cancel in the same chat. The old slot opens for someone else straight away. Online
          changes close a set time before the visit, as each hospital decides, and later requests go to the desk.
        </ChapterIntro>

        <Stage className="space-y-6">
          <div aria-hidden className="space-y-3">
            <Bubble from="patient">Can I move it to Friday afternoon?</Bubble>
            <Bubble from="assistant">Done. You&apos;re now booked for Friday at 4:00 PM, and your 10:30 AM slot is free for someone else.</Bubble>
          </div>
          <div aria-hidden data-scene="changes" className="space-y-3 rounded-2xl border border-white/10 bg-white/[0.03] p-4">
            {DAYS.map((row) => (
              <div key={row.day} className="grid grid-cols-[5.5rem_repeat(3,minmax(0,1fr))] items-center gap-2 text-[0.75rem]">
                <span className="text-mist">{row.day}</span>
                {row.slots.map((slot) => {
                  const isFrom = "from" in row && row.from === slot;
                  const isTo = "to" in row && row.to === slot;
                  return (
                    <span
                      key={slot}
                      data-move-from={isFrom || undefined}
                      data-move-to={isTo || undefined}
                      className={`relative grid h-14 place-items-center rounded-xl text-mist/80 tabular ${
                        isTo ? "" : "border border-dashed border-white/20"
                      }`}
                    >
                      {isFrom ? <span className="text-[0.6875rem]">Free again</span> : null}
                      {isTo ? (
                        <span
                          data-move-card
                          className="absolute inset-0 flex flex-col justify-center rounded-xl bg-[image:var(--gradient-brand)] px-3 text-left text-white shadow-[0_12px_28px_-10px_rgb(195_96_179/0.9)]"
                        >
                          <span className="text-[0.6875rem] opacity-85">Cardiology</span>
                          <span className="font-medium tabular">{slot}</span>
                        </span>
                      ) : (
                        !isFrom && slot
                      )}
                    </span>
                  );
                })}
              </div>
            ))}
          </div>
        </Stage>
      </div>
    </Chapter>
  );
}
