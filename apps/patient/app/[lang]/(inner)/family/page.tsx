import { localePath } from "@slotsense/i18n/locales";
import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { CalendarPlus } from "lucide-react";
import type { Metadata } from "next";

import { NOTICE_FRAME } from "@/components/notice";
import { ReadFailed } from "@/components/read-failed";
import { AddMemberForm } from "@/features/family/add-member-form";
import { birthDate, familySchema, relationshipLabel } from "@/features/family/family";
import { SignOutButton } from "@/features/sign-in/sign-out-button";
import { hospitalContext } from "@/lib/page-context";
import { readSignedIn } from "@/lib/signed-in";
import { languageOf } from "@/lib/text";

export async function generateMetadata(): Promise<Metadata> {
  const { messages } = await hospitalContext();
  return { title: messages.patient.family.title, robots: { index: false } };
}

/** The persons of the signed-in number and adding one with consent (E06-S02; frontend LLD 12.3 /family). */
export default async function FamilyPage() {
  const { locale, messages } = await hospitalContext();
  const texts = messages.patient.family;
  const read = await readSignedIn(`/family?locale=${locale}`, familySchema, locale, "/family");
  if (read.state === "failed") return <ReadFailed messages={messages} code={read.code} reference={read.reference} />;

  const family = read.data;
  const hasSelf = family.members.some((member) => member.relationship === "self");
  const offered = family.relationships
    .filter(({ code }) => code !== "self" || !hasSelf)
    .map(({ code }) => ({ code, label: relationshipLabel(code, family.relationships, locale, messages) }));
  return (
    <div className={cn(NOTICE_FRAME, "space-y-10")}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-2">
          <h1 className="text-display font-medium text-balance">{texts.title}</h1>
          <p className="text-muted-foreground">{texts.intro}</p>
        </div>
        <SignOutButton locale={locale} label={texts.signOut} failed={messages.problems.UNKNOWN} />
      </div>

      {family.members.length === 0 ? (
        <p className="rounded-lg border bg-card p-4">{texts.empty}</p>
      ) : (
        <ul className="divide-y rounded-lg border bg-card">
          {family.members.map((member) => (
            <li key={member.person_id} className="space-y-1 px-4 py-3">
              <p className="font-medium" lang={languageOf(member.full_name)}>
                {member.full_name}
              </p>
              <p className="text-body-sm text-muted-foreground">
                {relationshipLabel(member.relationship, family.relationships, locale, messages)}
                {member.date_of_birth && (
                  <>
                    {" · "}
                    {texts.born} <span className="tabular">{birthDate(member.date_of_birth, messages)}</span>
                  </>
                )}
              </p>
              {member.is_guardian && <p className="text-body-sm">{texts.guardian}</p>}
            </li>
          ))}
        </ul>
      )}

      {family.members.some((member) => member.can_book) && (
        <a href={localePath(locale, "/book")} className={cn(buttonVariants({ size: "lg" }), "h-auto min-h-12 whitespace-normal")}>
          <CalendarPlus aria-hidden />
          {texts.book}
        </a>
      )}

      <p className="text-body-sm text-muted-foreground">
        {texts.limit} <span className="tabular font-medium text-foreground">{family.max_members}</span>
      </p>
      {family.room_left > 0 ? (
        <div id="add" className="rounded-lg border bg-card p-4 md:p-6">
          <AddMemberForm
            locale={locale}
            texts={texts}
            problems={messages.problems}
            relationships={offered}
            consentTexts={family.consent_texts}
            today={family.today}
          />
        </div>
      ) : (
        <p className="rounded-lg border bg-card p-4 font-medium">{texts.full}</p>
      )}
    </div>
  );
}
