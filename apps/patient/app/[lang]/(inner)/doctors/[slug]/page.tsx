import { localePath } from "@slotsense/i18n/locales";
import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { Sparkles, UserX } from "lucide-react";
import type { Metadata } from "next";
import { cache } from "react";

import { Notice } from "@/components/notice";
import { ReadFailed } from "@/components/read-failed";
import { DoctorFacts } from "@/features/doctors/doctor-facts";
import { doctorSchema } from "@/features/doctors/doctors";
import { hospitalContext } from "@/lib/page-context";
import { readPublic } from "@/lib/public-read";

type Props = { params: Promise<{ slug: string }> };

/** One API read for the title and the page of a request. */
const doctorAt = cache((slug: string) => readPublic(`/doctors/${encodeURIComponent(slug)}`, doctorSchema));

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { messages } = await hospitalContext();
  const read = await doctorAt((await params).slug);
  return { title: read.state === "ok" ? read.data.name : messages.patient.doctors.gone };
}

/** A published doctor's profile (E09-S03-T04): the directory's facts, the approved bio and its AI label (E09-S05). */
export default async function DoctorPage({ params }: Props) {
  const { locale, messages } = await hospitalContext();
  const texts = messages.patient.doctors;
  const read = await doctorAt((await params).slug);
  const back = (
    <a href={localePath(locale, "/doctors")} className="inline-flex min-h-11 items-center font-medium text-link underline underline-offset-4">
      {texts.all}
    </a>
  );
  if (read.state === "missing") {
    return (
      <Notice icon={<UserX />} title={texts.gone}>
        <p>{texts.goneHint}</p>
        {back}
      </Notice>
    );
  }
  if (read.state === "failed") return <ReadFailed messages={messages} code={read.code} reference={read.reference} />;

  const doctor = read.data;
  return (
    <div className="mx-auto w-full max-w-3xl space-y-8 px-side py-10 md:px-8">
      {back}
      <header className="space-y-1">
        <h1 className="text-display font-medium text-balance">{doctor.name}</h1>
        {doctor.specialty !== null && (
          <p className="text-muted-foreground">{[doctor.specialty, doctor.department].filter(Boolean).join(" · ")}</p>
        )}
      </header>
      <DoctorFacts doctor={doctor} locale={locale} texts={texts} />
      {doctor.hpr_id !== null && (
        <p className="text-body-sm">
          <span className="text-muted-foreground">{texts.hpr}: </span>
          <span className="tabular">{doctor.hpr_id}</span>
        </p>
      )}
      {doctor.bio !== null && (
        <section aria-labelledby="about" className="space-y-2">
          <h2 id="about" className="text-title font-medium">
            {texts.about}
          </h2>
          <p className="whitespace-pre-line">{doctor.bio}</p>
          {doctor.bio_ai_assisted && (
            <p className="flex items-center gap-2 text-body-sm text-muted-foreground">
              <Sparkles aria-hidden className="size-4" />
              {texts.aiAssisted}
            </p>
          )}
        </section>
      )}
      <a href={`${localePath(locale, "/book")}?doctor=${doctor.slug}`} className={cn(buttonVariants({ size: "lg" }), "h-auto min-h-12")}>
        {texts.book}
      </a>
    </div>
  );
}
