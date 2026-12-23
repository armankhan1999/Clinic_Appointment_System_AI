import type { Metadata } from "next";

import { NOTICE_FRAME } from "@/components/notice";
import { ClaimForm } from "@/features/claim/claim-form";
import { hospitalContext } from "@/lib/page-context";

export async function generateMetadata(): Promise<Metadata> {
  const { messages } = await hospitalContext();
  return { title: messages.patient.claim.title, robots: { index: false } };
}

/** An adult dependant moves their profile to their own number (E06-S06; backend LLD 7.4 /family/claims). */
export default async function ClaimPage() {
  const { locale, messages } = await hospitalContext();
  const texts = messages.patient.claim;
  // A hint for the date picker only: the API decides age in the hospital's time zone.
  const today = new Date().toISOString().slice(0, 10);
  return (
    <div className={NOTICE_FRAME}>
      <div className="space-y-6">
        <h1 className="text-display font-medium text-balance">{texts.title}</h1>
        <p className="text-muted-foreground">{texts.intro}</p>
        <ClaimForm locale={locale} texts={texts} problems={messages.problems} today={today} />
      </div>
    </div>
  );
}
