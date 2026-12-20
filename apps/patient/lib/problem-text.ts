import type { Messages } from "@slotsense/i18n/messages";

/**
 * The patient's words for a problem code (frontend LLD 12.13); the API's own text is English for staff. For client
 * components, which get only the problem texts as props, not the whole catalogue.
 */
export function problemText(problems: Messages["problems"], code: string): string {
  const known: Record<string, string> = problems;
  return Object.hasOwn(known, code) ? known[code] : problems.UNKNOWN;
}
