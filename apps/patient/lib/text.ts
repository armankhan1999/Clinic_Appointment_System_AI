/*
 * The hospital writes its details as free text: the API gives neither their language nor a dialable number.
 */

/** `lang` for a hospital's own text, so that a screen reader does not read an English name with a Hindi voice. */
export function languageOf(text: string): "en" | "hi" | undefined {
  if (/\p{Script=Devanagari}/u.test(text)) return "hi";
  return /^[\p{Script=Latin}\p{Script=Common}]+$/u.test(text) ? "en" : undefined;
}

/** The tel: link of a phone number; null for anything else, such as two numbers or one with an extension. */
export function telephoneUri(phone: string): string | null {
  const digits = phone.replace(/[\s().-]/g, "");
  return /^\+?\d{3,15}$/.test(digits) ? `tel:${digits}` : null;
}
