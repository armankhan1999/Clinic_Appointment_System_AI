import { cn } from "@slotsense/ui/utils";
import type { Metadata } from "next";

import { NOTICE_FRAME } from "@/components/notice";
import { ReadFailed } from "@/components/read-failed";
import { familySchema } from "@/features/family/family";
import { RightsForm } from "@/features/rights/rights-form";
import { dueDate, rightsListSchema, textFor } from "@/features/rights/rights";
import { SignOutButton } from "@/features/sign-in/sign-out-button";
import { hospitalContext } from "@/lib/page-context";
import { readSignedIn } from "@/lib/signed-in";

export async function generateMetadata(): Promise<Metadata> {
  const { messages } = await hospitalContext();
  return { title: messages.patient.rights.title, robots: { index: false } };
}

/**
 * Data rights requests of the signed-in number: ask, then follow each one by its reference and the date its answer is
 * due (E02-S04-AC1; frontend LLD 12.6 /rights).
 */
export default async function RightsPage() {
  const { locale, messages } = await hospitalContext();
  const texts = messages.patient.rights;
  const [read, family] = await Promise.all([
    readSignedIn("/rights-requests", rightsListSchema, locale, "/rights"),
    readSignedIn(`/family?locale=${locale}`, familySchema, locale, "/rights"),
  ]);
  if (read.state === "failed") return <ReadFailed messages={messages} code={read.code} reference={read.reference} />;
  if (family.state === "failed") return <ReadFailed messages={messages} code={family.code} reference={family.reference} />;

  const persons = family.data.members
    .filter((member) => member.relationship !== "self")
    .map((member) => ({ id: member.person_id, name: member.full_name }));
  return (
    <div className={cn(NOTICE_FRAME, "space-y-10")}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-2">
          <h1 className="text-display font-medium text-balance">{texts.title}</h1>
          <p className="text-muted-foreground">{texts.intro}</p>
        </div>
        <SignOutButton locale={locale} label={texts.signOut} failed={messages.problems.UNKNOWN} />
      </div>

      <div className="rounded-lg border bg-card p-4 md:p-6">
        <RightsForm locale={locale} texts={texts} problems={messages.problems} persons={persons} />
      </div>

      <section aria-labelledby="rights-yours" className="space-y-3">
        <h2 id="rights-yours" className="text-title font-medium">
          {texts.yours}
        </h2>
        {read.data.items.length === 0 ? (
          <p className="text-muted-foreground">{texts.none}</p>
        ) : (
          <ul className="space-y-3">
            {read.data.items.map((item) => (
              <li key={item.reference} className="space-y-1 rounded-lg border bg-card p-4">
                <p className="font-medium">{textFor(texts.kinds, item.kind)}</p>
                <p>
                  {texts.reference}: <span className="tabular font-mono">{item.reference}</span>
                </p>
                <p>{textFor(texts.statuses, item.status)}</p>
                <p className="text-body-sm text-muted-foreground">{texts.due}: {dueDate(item.due_at, locale)}</p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
