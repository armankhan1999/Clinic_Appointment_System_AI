import { localePath, type Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { Phone, SearchX } from "lucide-react";
import type { Metadata } from "next";

import { ReadFailed } from "@/components/read-failed";
import { DoctorFacts } from "@/features/doctors/doctor-facts";
import {
  directorySchema,
  LANGUAGE_CHOICES,
  languageName,
  queryOf,
  readFilters,
  WITHIN_DAYS,
  type Doctor,
  type Filters,
} from "@/features/doctors/doctors";
import { hospitalContext } from "@/lib/page-context";
import { readPublic } from "@/lib/public-read";
import { telephoneUri } from "@/lib/text";

type Texts = Messages["patient"]["doctors"];
type Params = Record<string, string | string[] | undefined>;

export async function generateMetadata(): Promise<Metadata> {
  const { messages } = await hospitalContext();
  return { title: messages.patient.doctors.title };
}

const FIELD =
  "min-h-11 w-full rounded-md border border-input bg-background px-3 text-body focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring";
const LINK = "inline-flex min-h-11 items-center font-medium text-link underline underline-offset-4";

/**
 * The doctor directory (E09-S03): published doctors in the one neutral order, which the page states (AC1), 20 to a
 * page by cursor (AC4). The filters are a plain form, so the page works before or without its scripts.
 */
export default async function DoctorsPage({ searchParams }: { searchParams: Promise<Params> }) {
  const { tenant, locale, messages } = await hospitalContext();
  const texts = messages.patient.doctors;
  const filters = readFilters(await searchParams);
  const read = await readPublic(`/doctors?${queryOf(filters)}`, directorySchema);
  const page = localePath(locale, "/doctors");
  const { cursor, ...search } = filters;
  const firstPage = `${page}?${queryOf(search)}`;

  return (
    <div className="mx-auto w-full max-w-5xl space-y-8 px-side py-10 md:px-8">
      <header className="max-w-2xl space-y-3">
        <h1 className="text-display font-medium text-balance">{texts.title}</h1>
        <p className="text-muted-foreground">{texts.order}</p>
      </header>
      <SearchForm action={page} filters={search} locale={locale} texts={texts} />
      {read.state === "failed" && read.code === "INVALID_CURSOR" ? (
        <div role="status" className="space-y-2">
          <p>{texts.stale}</p>
          <a href={firstPage} className={LINK}>
            {texts.firstPage}
          </a>
        </div>
      ) : read.state === "failed" ? (
        <ReadFailed messages={messages} code={read.code} reference={read.reference} />
      ) : read.state === "missing" || read.data.items.length === 0 ? (
        <NoMatch phone={tenant.phone} texts={texts} clear={Object.keys(search).length > 0 ? page : null} />
      ) : (
        <section aria-labelledby="results" className="space-y-4">
          <h2 id="results" className="text-title font-medium">
            {texts.results}
          </h2>
          <ol className="space-y-4">
            {read.data.items.map((doctor) => (
              <li key={doctor.slug}>
                <DoctorCard doctor={doctor} locale={locale} texts={texts} />
              </li>
            ))}
          </ol>
          <div className="flex flex-wrap gap-x-6">
            {read.data.next_cursor !== null && (
              <a href={`${page}?${queryOf({ ...search, cursor: read.data.next_cursor })}`} className={LINK}>
                {texts.more}
              </a>
            )}
            {cursor !== undefined && (
              <a href={firstPage} className={LINK}>
                {texts.firstPage}
              </a>
            )}
          </div>
        </section>
      )}
    </div>
  );
}

function SearchForm({ action, filters, locale, texts }: { action: string; filters: Filters; locale: Locale; texts: Texts }) {
  return (
    <form
      action={action}
      method="get"
      role="search"
      aria-label={texts.filters}
      className="grid gap-4 rounded-lg border p-4 sm:grid-cols-2 lg:grid-cols-3"
    >
      <Field id="q" label={texts.specialty} hint={texts.specialtyHint}>
        <input id="q" name="q" type="search" maxLength={60} defaultValue={filters.q} aria-describedby="q-hint" className={FIELD} />
      </Field>
      <Field id="branch" label={texts.branch}>
        <input id="branch" name="branch" maxLength={120} defaultValue={filters.branch} className={FIELD} />
      </Field>
      <Field id="city" label={texts.city}>
        <input id="city" name="city" maxLength={80} autoComplete="address-level2" defaultValue={filters.city} className={FIELD} />
      </Field>
      <Field id="language" label={texts.language}>
        <select id="language" name="language" defaultValue={filters.language ?? ""} className={FIELD}>
          <option value="">{texts.anyLanguage}</option>
          {LANGUAGE_CHOICES.map((tag) => (
            <option key={tag} value={tag}>
              {languageName(tag, locale)}
            </option>
          ))}
        </select>
      </Field>
      <Field id="within_days" label={texts.availability}>
        <select id="within_days" name="within_days" defaultValue={filters.within_days ?? ""} className={FIELD}>
          <option value="">{texts.anyTime}</option>
          {WITHIN_DAYS.map((days) => (
            <option key={days} value={days}>
              {texts[`within${days}`]}
            </option>
          ))}
        </select>
      </Field>
      <div className="flex items-end">
        <button type="submit" className={cn(buttonVariants({ size: "lg" }), "w-full")}>
          {texts.show}
        </button>
      </div>
    </form>
  );
}

function Field({ id, label, hint, children }: { id: string; label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block font-medium">
        {label}
      </label>
      {children}
      {hint !== undefined && (
        <p id={`${id}-hint`} className="text-body-sm text-muted-foreground">
          {hint}
        </p>
      )}
    </div>
  );
}

function DoctorCard({ doctor, locale, texts }: { doctor: Doctor; locale: Locale; texts: Texts }) {
  const profile = localePath(locale, `/doctors/${doctor.slug}`);
  return (
    <article aria-labelledby={`doctor-${doctor.slug}`} className="space-y-4 rounded-lg border p-4">
      <div className="space-y-1">
        <h3 id={`doctor-${doctor.slug}`} className="text-title font-medium">
          {doctor.name}
        </h3>
        {doctor.specialty !== null && (
          <p className="text-muted-foreground">{[doctor.specialty, doctor.department].filter(Boolean).join(" · ")}</p>
        )}
      </div>
      <DoctorFacts doctor={doctor} locale={locale} texts={texts} />
      <a href={profile} aria-describedby={`doctor-${doctor.slug}`} className={LINK}>
        {texts.profile}
      </a>
    </article>
  );
}

/** E09-S03-AC3: no doctor matches; the patient can drop the filters or reach a person. */
function NoMatch({ phone, texts, clear }: { phone: string; texts: Texts; clear: string | null }) {
  const call = telephoneUri(phone);
  return (
    <section role="status" aria-labelledby="none" className="flex max-w-2xl flex-col items-start gap-3 rounded-lg border p-6">
      <SearchX aria-hidden className="size-6" />
      <h2 id="none" className="text-title font-medium">
        {texts.noneTitle}
      </h2>
      <p>{texts.noneHint}</p>
      <div className="flex flex-wrap items-center gap-4">
        {clear !== null && (
          <a href={clear} className={LINK}>
            {texts.clear}
          </a>
        )}
        {call !== null && (
          <a href={call} className={cn(buttonVariants({ size: "lg" }), "h-auto min-h-12")}>
            <Phone aria-hidden />
            {texts.talkToStaff}
          </a>
        )}
      </div>
    </section>
  );
}
