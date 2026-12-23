import { z } from "zod";

/** A doctor as the directory shows them (`DirectoryDoctor` in clinic/org/app/directory.py); hidden fields are null. */
export const doctorSchema = z.object({
  slug: z.string().regex(/^[a-z0-9-]{3,80}$/),
  name: z.string(),
  specialty: z.string().nullable(),
  department: z.string().nullable(),
  qualifications: z.string().nullable(),
  languages: z.array(z.string()).nullable(),
  consult_modes: z.array(z.string()).nullable(),
  bio: z.string().nullable(),
  bio_ai_assisted: z.boolean(),
  fee_paise: z.number().int().nonnegative().nullable(),
  registration_council: z.string().nullable(),
  registration_number: z.string().nullable(),
  hpr_id: z.string().nullable(),
  registration_checked: z.boolean(),
  branches: z.array(z.object({ name: z.string(), city: z.string().nullable() })),
  next_slot: z.object({ start: z.iso.datetime({ offset: true }), branch_name: z.string(), time_zone: z.string() }).nullable(),
  distance_km: z.number().nonnegative().nullable(),
});

export const directorySchema = z.object({
  items: z.array(doctorSchema),
  next_cursor: z.string().nullable(),
  order_rule: z.string(),
});

export type Doctor = z.infer<typeof doctorSchema>;

/** Languages a patient can pick: the common languages of India's hospitals, named in the page's language. */
export const LANGUAGE_CHOICES = ["en", "hi", "kn", "ta", "te", "ml", "mr", "gu", "bn", "pa", "or", "ur"] as const;
export const WITHIN_DAYS = ["1", "2", "7"] as const;

export interface Filters {
  q?: string;
  branch?: string;
  city?: string;
  language?: string;
  within_days?: string;
  cursor?: string;
}

const LIMITS: Record<keyof Filters, number> = { q: 60, branch: 120, city: 80, language: 3, within_days: 1, cursor: 200 };

/** The filters of an address, kept only when the API would accept them, so a changed link shows the first page. */
export function readFilters(params: Record<string, string | string[] | undefined>): Filters {
  const filters: Filters = {};
  for (const key of Object.keys(LIMITS) as (keyof Filters)[]) {
    const value = params[key];
    const text = typeof value === "string" ? value.trim() : "";
    if (text !== "" && text.length <= LIMITS[key]) filters[key] = text;
  }
  if (filters.language !== undefined && !(LANGUAGE_CHOICES as readonly string[]).includes(filters.language)) delete filters.language;
  if (filters.within_days !== undefined && !(WITHIN_DAYS as readonly string[]).includes(filters.within_days)) delete filters.within_days;
  return filters;
}

export const queryOf = (filters: Filters): string => new URLSearchParams(Object.entries(filters)).toString();

const region = (locale: string) => `${locale}-IN`;

export function feeText(paise: number, locale: string): string {
  return new Intl.NumberFormat(region(locale), { style: "currency", currency: "INR", maximumFractionDigits: 2, minimumFractionDigits: 0 }).format(
    paise / 100,
  );
}

/** A slot's time on the clock of its branch, which is the time the patient must be there. */
export function slotText(start: string, timeZone: string, locale: string): string {
  return new Intl.DateTimeFormat(region(locale), {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
    timeZone,
  }).format(new Date(start));
}

export function languageName(tag: string, locale: string): string {
  try {
    return new Intl.DisplayNames([region(locale)], { type: "language" }).of(tag) ?? tag;
  } catch {
    return tag; // a tag Intl does not know is shown as it is
  }
}
