import { localePath } from "@slotsense/i18n/locales";
import type { Metadata } from "next";
import Link from "next/link";

import { NOTICE_FRAME } from "@/components/notice";
import { SignInForm } from "@/features/sign-in/sign-in-form";
import { hospitalContext } from "@/lib/page-context";
import { afterSignIn } from "@/lib/signed-in";

export async function generateMetadata(): Promise<Metadata> {
  const { messages } = await hospitalContext();
  return { title: messages.patient.signIn.title, robots: { index: false } };
}

/** Phone number, then the code sent to it (P8-S03; frontend LLD 12.9). Comes back to `next`, a page of this site. */
export default async function SignInPage({ searchParams }: { searchParams: Promise<{ next?: string | string[] }> }) {
  const { locale, messages } = await hospitalContext();
  const { next } = await searchParams;
  const texts = messages.patient.signIn;
  return (
    <div className={NOTICE_FRAME}>
      <div className="space-y-6">
        <h1 className="text-display font-medium text-balance">{texts.title}</h1>
        <p className="text-muted-foreground">{texts.intro}</p>
        <noscript>
          <p className="font-medium">{texts.noScript}</p>
        </noscript>
        <SignInForm
          locale={locale}
          texts={texts}
          problems={messages.problems}
          next={afterSignIn(typeof next === "string" ? next : undefined)}
        />
        <p className="border-t pt-4 text-body-sm">
          <Link href={localePath(locale, "/claim")} className="font-medium text-link underline underline-offset-4">
            {messages.patient.claim.title}
          </Link>
        </p>
      </div>
    </div>
  );
}
