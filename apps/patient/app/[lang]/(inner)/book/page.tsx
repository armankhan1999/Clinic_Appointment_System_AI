import { localePath } from "@slotsense/i18n/locales";
import { UserCheck } from "lucide-react";
import type { Metadata } from "next";

import { NOTICE_FRAME } from "@/components/notice";
import { PhoneNumber } from "@/components/phone-number";
import { ReadFailed } from "@/components/read-failed";
import { PersonPicker } from "@/features/booking/person-picker";
import { familySchema, personLabel } from "@/features/family/family";
import { hospitalContext } from "@/lib/page-context";
import { readSignedIn } from "@/lib/signed-in";

export async function generateMetadata(): Promise<Metadata> {
  const { messages } = await hospitalContext();
  return { title: messages.patient.book.title, robots: { index: false } };
}

/**
 * Booking, step one: who the visit is for (E06-S03-T04). A number with only its own person skips the question
 * (E06-S03-AC4). The choice is shown as name, relationship and date of birth so no one is booked under the wrong name.
 */
export default async function BookPage({ searchParams }: { searchParams: Promise<{ for?: string | string[] }> }) {
  const { tenant, locale, messages } = await hospitalContext();
  const texts = messages.patient.book;
  const read = await readSignedIn(`/family?locale=${locale}`, familySchema, locale, "/book");
  if (read.state === "failed") return <ReadFailed messages={messages} code={read.code} reference={read.reference} />;

  const family = read.data;
  const people = family.members
    .filter((member) => member.can_book)
    .map((member) => ({ personId: member.person_id, label: personLabel(member, family, locale, messages) }));
  const asked = (await searchParams).for;
  const onlySelf = people.length === 1 && family.members.find((m) => m.can_book)?.relationship === "self";
  const chosen = onlySelf ? people[0] : people.find((person) => person.personId === asked);
  const familyPage = localePath(locale, "/family");

  return (
    <div className={NOTICE_FRAME}>
      <div className="space-y-6">
        <h1 className="text-display font-medium text-balance">{texts.title}</h1>
        {people.length === 0 ? (
          <>
            <p>{texts.noOne}</p>
            <a href={`${familyPage}#add`} className="inline-flex min-h-11 items-center font-medium text-link underline underline-offset-4">
              {texts.toFamily}
            </a>
          </>
        ) : chosen === undefined ? (
          <PersonPicker
            people={people}
            texts={texts}
            addHref={family.room_left > 0 ? `${familyPage}#add` : null}
            chosen={typeof asked === "string" ? asked : undefined}
          />
        ) : (
          <>
            <section aria-labelledby="chosen" className="flex items-start gap-3 rounded-lg border border-primary bg-primary-soft p-4">
              <UserCheck aria-hidden className="mt-0.5 size-6 shrink-0" />
              <div className="space-y-1">
                <h2 id="chosen" className="text-body-sm text-muted-foreground">
                  {texts.for}
                </h2>
                <p className="text-title font-medium">{chosen.label}</p>
                {!onlySelf && (
                  <a href={localePath(locale, "/book")} className="inline-flex min-h-11 items-center font-medium text-link underline underline-offset-4">
                    {texts.change}
                  </a>
                )}
              </div>
            </section>
            <p>{texts.next}</p>
            {tenant.phone !== "" && <PhoneNumber phone={tenant.phone} />}
          </>
        )}
      </div>
    </div>
  );
}
