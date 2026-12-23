import { isApiError } from "@slotsense/api-client/errors";
import type { Messages } from "@slotsense/i18n/messages";

import { editedSchema, type Member } from "@/features/family/family";
import { patientApi } from "@/lib/browser-api";
import { problemText } from "@/lib/problem-text";

type FamilyTexts = Messages["patient"]["family"];

export interface Correction {
  full_name?: string;
  date_of_birth?: string;
  sex?: string;
}

/** PATCH /family/{person_id}: a new date of birth answers `code_sent` first, and is saved only with that code. */
export const editMember = (personId: string, correction: Correction, key: string, code?: { challenge_id: string; code: string }) =>
  patientApi.apiRequest(`/family/${personId}`, editedSchema, {
    method: "PATCH",
    idempotencyKey: key,
    body: { ...correction, ...code },
  });

/** DELETE /family/{link_id}: ends the link; the person's hospital record stays (E06-S08-AC1). */
export const removeMember = (linkId: string) => patientApi.apiRequestNoContent(`/family/${linkId}`, { method: "DELETE" });

/** The fields that differ from the stored member: an unchanged save sends nothing. */
export function correctionOf(member: Member, draft: Required<Correction>): Correction {
  const correction: Correction = {};
  const name = draft.full_name.trim().replace(/\s+/g, " ");
  if (name !== member.full_name) correction.full_name = name;
  if (draft.date_of_birth !== "" && draft.date_of_birth !== member.date_of_birth) correction.date_of_birth = draft.date_of_birth;
  if (draft.sex !== "" && draft.sex !== member.sex) correction.sex = draft.sex;
  return correction;
}

/**
 * The patient's words for a refused edit or removal (E06-S08-AC2, AC4): a visit ahead is named with its doctor and
 * time on the hospital's clock; a code that could not be sent says to retry or ask at the desk.
 */
export function refusalText(error: unknown, member: Member, texts: FamilyTexts, problems: Messages["problems"], locale: string): string {
  if (!isApiError(error)) return problems.UNKNOWN;
  const { reason, doctor_name: doctor, start, time_zone: zone } = error.details;
  if (error.code === "CONFLICT" && reason === "visit_ahead" && typeof start === "string" && typeof zone === "string") {
    const when = new Intl.DateTimeFormat(`${locale}-IN`, {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone: zone,
    }).format(new Date(start));
    return texts.visitAhead
      .replace("{name}", member.full_name)
      .replace("{doctor}", typeof doctor === "string" ? doctor : "")
      .replace("{when}", when);
  }
  if (error.code === "CONFLICT" && reason === "self_link") return texts.problems.self_link;
  if (error.code === "PROVIDER_UNAVAILABLE") return texts.problems.not_sent;
  return problemText(problems, error.code);
}
