import type { Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { z } from "zod";

/** GET /api/patient/v1/family (`FamilyOut` in clinic/patients/api/schemas.py). */
const memberSchema = z.object({
  person_id: z.string(),
  link_id: z.string(),
  full_name: z.string(),
  relationship: z.string(),
  date_of_birth: z.iso.date().nullable(),
  sex: z.string().nullable(),
  can_book: z.boolean(),
  is_guardian: z.boolean(),
  /** A new date of birth waits for the hospital to check it (E06-S08-AC3). */
  date_of_birth_waiting: z.boolean(),
});

const relationshipSchema = z.object({
  code: z.string(),
  label_en: z.string().nullable(),
  label_hi: z.string().nullable(),
});

const consentTextSchema = z.object({
  notice_version_id: z.string(),
  kind: z.enum(["consent_text", "guardian_consent"]),
  locale: z.string(),
  body_text: z.string(),
});

export const familySchema = z.object({
  members: z.array(memberSchema),
  max_members: z.number().int(),
  room_left: z.number().int(),
  relationships: z.array(relationshipSchema),
  consent_texts: z.array(consentTextSchema),
  /** The hospital's date: ages count from it, not from the phone's clock. */
  today: z.iso.date(),
});

/** PATCH /api/patient/v1/family/{person_id} (`EditedOut`): `code_sent` means nothing was saved yet. */
export const editedSchema = z.object({
  member: memberSchema,
  code_sent: z.object({ challenge_id: z.string(), destination_last4: z.string() }).nullable(),
  review: z.object({ change_request_id: z.string(), date_of_birth: z.iso.date() }).nullable(),
});

export type Family = z.infer<typeof familySchema>;
export type Member = z.infer<typeof memberSchema>;
export type Relationship = z.infer<typeof relationshipSchema>;
export type ConsentText = z.infer<typeof consentTextSchema>;

const AGE_OF_MAJORITY = 18; // DPDP Act 2023 s.2(f): a younger person's consent is the guardian's

/** The hospital's own label in this language, else the standard one; the code itself only if neither exists. */
export function relationshipLabel(code: string, relationships: Relationship[], locale: Locale, messages: Messages): string {
  const own = relationships.find((each) => each.code === code);
  const label = locale === "hi" ? own?.label_hi : own?.label_en;
  const standard: Record<string, string> = messages.patient.relationships;
  return label ?? (Object.hasOwn(standard, code) ? standard[code] : code);
}

/** "03 Jul 2015" or "03 जुलाई 2015": the day first and the month as a word, so no one reads it the US way. */
export function birthDate(iso: string, messages: Messages): string {
  const [year, month, day] = iso.split("-");
  return `${day} ${messages.patient.months[Number(month) - 1]} ${year}`;
}

/** `Rohan Verma (child, 03 Jul 2015)`: how a person is named wherever a booking is for them (E06-S03-AC1, AC3). */
export function personLabel(member: Member, family: Family, locale: Locale, messages: Messages): string {
  const relationship = relationshipLabel(member.relationship, family.relationships, locale, messages);
  const born = member.date_of_birth === null ? "" : `, ${birthDate(member.date_of_birth, messages)}`;
  return `${member.full_name} (${relationship}${born})`;
}

export function ageOn(dateOfBirth: string, today: string): number {
  const [born, now] = [dateOfBirth, today].map((iso) => iso.split("-").map(Number));
  const beforeBirthday = now[1] < born[1] || (now[1] === born[1] && now[2] < born[2]);
  return now[0] - born[0] - (beforeBirthday ? 1 : 0);
}

export const isMinor = (dateOfBirth: string, today: string): boolean => ageOn(dateOfBirth, today) < AGE_OF_MAJORITY;

/** The consent text a member of this age is added under: the guardian's for a child. */
export function consentFor(dateOfBirth: string, today: string, texts: ConsentText[]): ConsentText | undefined {
  const kind = isMinor(dateOfBirth, today) ? "guardian_consent" : "consent_text";
  return texts.find((text) => text.kind === kind);
}
