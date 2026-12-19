/** Languages with a complete catalogue in messages/. A hospital's own languages narrow this when the API has them. */
export const LOCALES = ["en", "hi"] as const;
export type Locale = (typeof LOCALES)[number];

export const DEFAULT_LOCALE: Locale = "en";

/** Each language in its own words, so people find theirs whatever the page is in. */
export const LOCALE_NAMES: Record<Locale, string> = { en: "English", hi: "हिन्दी" };

/** The catalogue language of a tag such as "hi-IN"; null when there is none. */
export function toLocale(tag: string | null | undefined): Locale | null {
  const language = tag?.trim().toLowerCase().split("-")[0];
  return LOCALES.find((locale) => locale === language) ?? null;
}

/** "/hi/doctors" is the Hindi "/doctors". A path without a language prefix has none: "/hindi" is an ordinary path. */
export function splitLocale(pathname: string): { locale: Locale | null; path: string } {
  const [, first = "", ...rest] = pathname.split("/");
  const locale = LOCALES.find((each) => each === first) ?? null;
  return locale === null ? { locale, path: pathname } : { locale, path: `/${rest.join("/")}` };
}

export const localePath = (locale: Locale, path: string): string => (path === "/" ? `/${locale}` : `/${locale}${path}`);

export interface LanguageHints {
  /** The language in the path: the visitor, or the message they came from, asked for it. */
  path: Locale | null;
  cookie: string | undefined;
  tenantDefault: string | undefined;
  acceptLanguage: string | null;
}

/** The order of frontend LLD 12.14. */
export function chooseLocale({ path, cookie, tenantDefault, acceptLanguage }: LanguageHints): Locale {
  return path ?? toLocale(cookie) ?? toLocale(tenantDefault) ?? fromAcceptLanguage(acceptLanguage) ?? DEFAULT_LOCALE;
}

/** The first language we have, in the order the browser prefers them (RFC 9110, 12.5.4). */
function fromAcceptLanguage(header: string | null): Locale | null {
  const ranges = (header ?? "").split(",").map((range) => {
    const [tag, ...parameters] = range.split(";");
    const weight = parameters.map((each) => each.trim()).find((each) => each.startsWith("q="));
    return { locale: toLocale(tag), weight: weight === undefined ? 1 : Number(weight.slice(2)) };
  });
  const [best] = ranges.filter(({ locale, weight }) => locale !== null && weight > 0).sort((a, b) => b.weight - a.weight);
  return best?.locale ?? null;
}
