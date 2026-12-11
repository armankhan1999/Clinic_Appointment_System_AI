import { Chapter, ChapterIntro, Stage } from "@/components/chapter";
import { Bubble } from "@/components/scenes/chat";
import { SlotBoard } from "@/components/scenes/slot-board";

const FACTS = [
  "Offers only open slots, from each doctor's real hours and leave days.",
  "Two patients can never hold the same slot: the database refuses the second booking.",
  "Every booking gets a reference number the desk can look up.",
] as const;

export function Booking() {
  return (
    <Chapter id="booking" className="pt-24 pb-40 md:pt-28">
      <div data-scene="booking" className="container-story grid items-center gap-12 lg:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)]">
        <ChapterIntro id="booking" title="A message becomes a booking" status="live" facts={FACTS}>
          Patients message the hospital&apos;s assistant on Telegram. It checks availability, offers times and
          books the one they pick, then confirms with a reference number.
        </ChapterIntro>

        <Stage className="space-y-5">
          <div aria-hidden className="flex flex-col gap-2.5">
            <Bubble from="patient">Hi, I need a cardiology appointment tomorrow morning.</Bubble>
            <Bubble from="assistant">Cardiology has 10:00 AM, 10:30 AM and 11:30 AM free tomorrow. Which one suits you?</Bubble>
            <Bubble from="patient">10:30 please</Bubble>
            <Bubble from="assistant">
              Booked for tomorrow at 10:30 AM. Your reference is APT-000482. I&apos;ll remind you the day before and
              two hours before.
            </Bubble>
          </div>
          <div aria-hidden className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
            <p className="mb-4 font-heading text-[0.875rem] text-white">Tomorrow, morning OPD</p>
            <SlotBoard />
          </div>
        </Stage>
      </div>
    </Chapter>
  );
}
