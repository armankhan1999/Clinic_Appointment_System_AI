import { localePath, type Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { cn } from "@slotsense/ui/utils";
import { UserCheck } from "lucide-react";
import type { Metadata } from "next";

import { NOTICE_FRAME } from "@/components/notice";
import { PhoneNumber } from "@/components/phone-number";
import { ReadFailed } from "@/components/read-failed";
import { byDay, clockText, readStep, stepHref, timesSchema, type Step } from "@/features/booking/booking";
import { ConfirmBooking } from "@/features/booking/confirm-booking";
import { PersonPicker } from "@/features/booking/person-picker";
import { directorySchema } from "@/features/doctors/doctors";
import { familySchema, personLabel } from "@/features/family/family";
import { hospitalContext } from "@/lib/page-context";
import { readPublic } from "@/lib/public-read";
import { readSignedIn } from "@/lib/signed-in";

export async function generateMetadata(): Promise<Metadata> {
  const { messages } = await hospitalContext();
  return { title: messages.patient.book.title, robots: { index: false } };
}

const LINK = "inline-flex min-h-11 items-center font-medium text-link underline underline-offset-4";

type Params = Record<string, string | string[] | undefined>;

/**
 * Booking in four steps, each in the address (E06-S03-T04): who the visit is for, the doctor, the time, then one
 * Confirm. A number with only its own person skips the first question (E06-S03-AC4). The person is shown as name,
 * relationship and date of birth up to the Confirm, so no one is booked under the wrong name (E06-S03-AC3); the API
 * binds the chosen id to the signed-in number (E06-S03-AC5).
 */
export default async function BookPage({ searchParams }: { searchParams: Promise<Params> }) {
  const { tenant, locale, messages } = await hospitalContext();
  const texts = messages.patient.book;
  const params = await searchParams;
  const step = readStep(params);
  const read = await readSignedIn(`/family?locale=${locale}`, familySchema, locale, "/book");
  if (read.state === "failed") return <ReadFailed messages={messages} code={read.code} reference={read.reference} />;

  const family = read.data;
  const people = family.members
    .filter((member) => member.can_book)
    .map((member) => ({ personId: member.person_id, label: personLabel(member, family, locale, messages) }));
  const onlySelf = people.length === 1 && family.members.find((m) => m.can_book)?.relationship === "self";
  const chosen = onlySelf ? people[0] : people.find((person) => person.personId === step.for);
  const familyPage = localePath(locale, "/family");
  const at: Step = { ...step, for: chosen?.personId };

  let body;
  if (people.length === 0) {
    body = (
      <>
        <p>{texts.noOne}</p>
        <a href={`${familyPage}#add`} className={LINK}>
          {texts.toFamily}
        </a>
      </>
    );
  } else if (chosen === undefined) {
    body = (
      <PersonPicker
        people={people}
        texts={texts}
        addHref={family.room_left > 0 ? `${familyPage}#add` : null}
        chosen={step.for}
        doctor={step.doctor}
      />
    );
  } else {
    body = (
      <>
        <section aria-labelledby="chosen" className="flex items-start gap-3 rounded-lg border border-primary bg-primary-soft p-4">
          <UserCheck aria-hidden className="mt-0.5 size-6 shrink-0" />
          <div className="space-y-1">
            <h2 id="chosen" className="text-body-sm text-muted-foreground">
              {texts.for}
            </h2>
            <p className="text-title font-medium">{chosen.label}</p>
            {!onlySelf && (
              <a href={stepHref(locale, { doctor: step.doctor })} className={LINK}>
                {texts.change}
              </a>
            )}
          </div>
        </section>
        {step.doctor === undefined ? (
          <DoctorStep locale={locale} messages={messages} at={at} q={typeof params.q === "string" ? params.q.trim().slice(0, 60) : ""} />
        ) : (
          <TimeStep locale={locale} messages={messages} at={{ ...at, doctor: step.doctor }} personLabel={chosen.label} />
        )}
        {tenant.phone !== "" && <PhoneNumber phone={tenant.phone} />}
      </>
    );
  }

  return (
    <div className={NOTICE_FRAME}>
      <div className="space-y-6">
        <h1 className="text-display font-medium text-balance">{texts.title}</h1>
        {body}
      </div>
    </div>
  );
}

interface StepProps {
  locale: Locale;
  messages: Messages;
  at: Step;
}

/** Published doctors only, from the same directory as /doctors and in its neutral order (E09-S03). */
async function DoctorStep({ locale, messages, at, q }: StepProps & { q: string }) {
  const texts = messages.patient.book;
  const read = await readPublic(`/doctors${q === "" ? "" : `?${new URLSearchParams({ q })}`}`, directorySchema);
  if (read.state === "failed") return <ReadFailed messages={messages} code={read.code} reference={read.reference} />;
  const doctors = read.state === "ok" ? read.data.items : [];
  return (
    <section aria-labelledby="doctor-step" className="space-y-4">
      <h2 id="doctor-step" className="text-title font-medium">
        {texts.doctorStep}
      </h2>
      <form method="get" className="flex flex-wrap items-end gap-3">
        <input type="hidden" name="for" value={at.for} />
        <div className="space-y-1">
          <label htmlFor="book-q" className="block font-medium">
            {texts.search}
          </label>
          <Input id="book-q" name="q" defaultValue={q} maxLength={60} className="h-12 max-w-sm" />
        </div>
        <button type="submit" className={cn(buttonVariants({ variant: "outline", size: "lg" }), "h-12")}>
          {texts.find}
        </button>
      </form>
      {doctors.length === 0 ? (
        <p role="status">{texts.noDoctors}</p>
      ) : (
        <ul className="space-y-3">
          {doctors.map((doctor) => (
            <li key={doctor.slug}>
              <a
                href={stepHref(locale, { for: at.for, doctor: doctor.slug })}
                className="flex min-h-14 flex-col justify-center rounded-lg border bg-card px-4 py-3 hover:border-primary focus-visible:ring-4 focus-visible:ring-ring/25 focus-visible:outline-none"
              >
                <span className="font-medium">{doctor.name}</span>
                {(doctor.specialty ?? doctor.department) !== null && (
                  <span className="text-body-sm text-muted-foreground">{doctor.specialty ?? doctor.department}</span>
                )}
              </a>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** The doctor's free times by day; with a time chosen, the summary and the one Confirm. */
async function TimeStep({ locale, messages, at, personLabel }: StepProps & { at: Step & { doctor: string }; personLabel: string }) {
  const texts = messages.patient.book;
  const read = await readPublic(`/availability?${new URLSearchParams({ doctor: at.doctor })}`, timesSchema);
  if (read.state === "failed") return <ReadFailed messages={messages} code={read.code} reference={read.reference} />;
  const otherDoctor = (
    <a href={stepHref(locale, { for: at.for })} className={LINK}>
      {texts.otherDoctor}
    </a>
  );
  if (read.state === "missing") {
    return (
      <div role="status" className="space-y-2">
        <p>{messages.patient.doctors.gone}</p>
        {otherDoctor}
      </div>
    );
  }
  const { doctor_name: doctorName, slots } = read.data;
  const timesHref = stepHref(locale, { for: at.for, doctor: at.doctor });

  if (at.start !== undefined) {
    const slot = slots.find((s) => s.branch_id === at.branch && Date.parse(s.start) === Date.parse(at.start ?? ""));
    if (slot === undefined) {
      return (
        <div role="status" className="space-y-2">
          <p>{texts.notListed}</p>
          <a href={timesHref} className={LINK}>
            {texts.otherTime}
          </a>
        </div>
      );
    }
    const when = new Intl.DateTimeFormat(`${locale}-IN`, {
      weekday: "short",
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "numeric",
      minute: "2-digit",
      timeZone: slot.time_zone,
    }).format(new Date(slot.start));
    return (
      <section aria-labelledby="confirm-step" className="space-y-4">
        <h2 id="confirm-step" className="text-title font-medium">
          {texts.confirmStep}
        </h2>
        <dl className="grid gap-x-6 gap-y-2 rounded-lg border bg-card p-4 sm:grid-cols-[auto_1fr]">
          <dt className="text-muted-foreground">{texts.for}</dt>
          <dd className="font-medium">{personLabel}</dd>
          <dt className="text-muted-foreground">{texts.doctor}</dt>
          <dd className="font-medium">{doctorName}</dd>
          <dt className="text-muted-foreground">{texts.branch}</dt>
          <dd className="font-medium">{slot.branch_name}</dd>
          <dt className="text-muted-foreground">{texts.when}</dt>
          <dd className="tabular font-medium">{when}</dd>
        </dl>
        <ConfirmBooking
          request={{ person_id: at.for ?? "", doctor: at.doctor, branch_id: slot.branch_id, start: slot.start }}
          locale={locale}
          texts={texts}
          problems={messages.problems}
          timesHref={timesHref}
        />
      </section>
    );
  }

  const days = byDay(slots, locale);
  const branches = new Set(slots.map((slot) => slot.branch_id));
  return (
    <section aria-labelledby="time-step" className="space-y-4">
      <h2 id="time-step" className="text-title font-medium">
        {texts.timeStep}: {doctorName}
      </h2>
      {days.length === 0 ? (
        <p role="status">{texts.noTimes}</p>
      ) : (
        <>
          <p className="text-body-sm text-muted-foreground">{texts.timeHint}</p>
          {days.map((day) => (
            <section key={day.day} aria-labelledby={`day-${day.day}`} className="space-y-2">
              <h3 id={`day-${day.day}`} className="font-medium">
                {day.label}
              </h3>
              <ul className="flex flex-wrap gap-2">
                {day.slots.map((slot) => (
                  <li key={`${slot.branch_id}-${slot.start}`}>
                    <a
                      href={stepHref(locale, { ...at, branch: slot.branch_id, start: slot.start })}
                      className={cn(buttonVariants({ variant: "outline" }), "h-auto min-h-11 flex-col gap-0 px-4 py-2")}
                    >
                      <span className="tabular font-medium">{clockText(slot, locale)}</span>
                      {branches.size > 1 && <span className="text-body-sm text-muted-foreground">{slot.branch_name}</span>}
                    </a>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </>
      )}
      {otherDoctor}
    </section>
  );
}
