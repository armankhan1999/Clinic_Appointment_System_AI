import en from "../messages/en.json";
import hi from "../messages/hi.json";

import type { Locale } from "./locales";

export type Messages = typeof en;

const CATALOGUES: Record<Locale, Messages> = { en, hi };

/**
 * All product text in one language. For the server: a client component gets the strings it shows as props, so that no
 * catalogue is ever sent to a phone.
 */
export const messagesFor = (locale: Locale): Messages => CATALOGUES[locale];

/** What to tell a patient about a problem code (LLD 12.13). The server's own detail text is English for staff. */
export function problemMessage({ problems }: Messages, code: string): string {
  const known: Record<string, string> = problems;
  return Object.hasOwn(known, code) ? known[code] : problems.UNKNOWN;
}
