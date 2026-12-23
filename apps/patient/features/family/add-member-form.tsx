"use client";

import { isApiError } from "@slotsense/api-client/errors";
import { localePath, type Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { cn } from "@slotsense/ui/utils";
import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { z } from "zod";

import { consentFor, type ConsentText } from "@/features/family/family";
import { patientApi } from "@/lib/browser-api";
import { problemText } from "@/lib/problem-text";
import { languageOf } from "@/lib/text";

const addedSchema = z.object({ person_id: z.string(), full_name: z.string() });

const SEXES = ["female", "male", "other", "undisclosed"] as const;
const NAME_MAX = 100; // clinic/patients/domain/family.py NAME_MAX; the API checks it again

type FieldName = "full_name" | "date_of_birth" | "sex" | "relationship" | "agree";
type FamilyTexts = Messages["patient"]["family"];
type ProblemCode = keyof FamilyTexts["problems"];
type Problems = Partial<Record<FieldName, ProblemCode>>;

export interface MemberDraft {
  full_name: string;
  date_of_birth: string;
  sex: string;
  relationship: string;
  agree: boolean;
}

/** What the form refuses before asking the API: the same rules, so most mistakes are shown at once. */
export function draftProblems(draft: MemberDraft, today: string): Problems {
  const problems: Problems = {};
  const name = draft.full_name.trim().replace(/\s+/g, " ");
  if (name === "") problems.full_name = "required";
  else if (name.length < 2 || name.length > NAME_MAX || /\d/.test(name)) problems.full_name = "invalid_name";
  if (draft.date_of_birth === "") problems.date_of_birth = "required";
  else if (draft.date_of_birth > today) problems.date_of_birth = "in_future";
  if (draft.sex === "") problems.sex = "required";
  if (draft.relationship === "") problems.relationship = "required";
  if (!draft.agree) problems.agree = "agree";
  return problems;
}

/** The API's refusal as field problems (RFC 9457 `errors`), or one message for the whole form. */
export function refusalProblems(error: unknown): { fields: Problems; form: ProblemCode | null } {
  if (!isApiError(error)) return { fields: {}, form: null };
  if (error.code === "MEMBER_EXISTS") return { fields: { full_name: "exists" }, form: null };
  if (error.code === "CONFLICT" && error.details.reason === "holder_not_active") return { fields: {}, form: "not_active" };
  // The hospital's limit, filled since the page loaded: never an upgrade offer (E06-S02-AC4).
  if (error.code === "PLAN_LIMIT_REACHED" && error.details.reason === "family_members") {
    return { fields: {}, form: "family_full" };
  }
  const fields: Problems = {};
  let form: ProblemCode | null = null;
  for (const { pointer, code } of error.fieldProblems) {
    const known = isProblemCode(code) ? code : "invalid_choice";
    const name = pointer.slice(1);
    if (name === "notice_version_id") form = known;
    else if (isApiField(name)) fields[name] = known;
  }
  return { fields, form };
}

const PROBLEM_CODES: readonly ProblemCode[] = [
  "required", "invalid_name", "in_future", "too_old", "invalid_choice", "self_exists", "agree", "consent_changed",
  "no_consent_text", "exists", "not_active", "family_full",
];
const isProblemCode = (code: string): code is ProblemCode => (PROBLEM_CODES as readonly string[]).includes(code);
const isApiField = (name: string): name is Exclude<FieldName, "agree"> =>
  ["full_name", "date_of_birth", "sex", "relationship"].includes(name);

interface AddMemberFormProps {
  locale: Locale;
  texts: FamilyTexts;
  problems: Messages["problems"];
  /** Offered codes with their labels in this language; `self` only while the holder is not on the list. */
  relationships: { code: string; label: string }[];
  consentTexts: ConsentText[];
  today: string;
}

export function AddMemberForm({ locale, texts, problems, relationships, consentTexts, today }: AddMemberFormProps) {
  const router = useRouter();
  const empty: MemberDraft = { full_name: "", date_of_birth: "", sex: "", relationship: "", agree: false };
  const [draft, setDraft] = useState(empty);
  const [fieldProblems, setFieldProblems] = useState<Problems>({});
  const [formProblem, setFormProblem] = useState<string | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // One key per person being added: a retry of the same tap is replayed, never added twice.
  const key = useRef<string | null>(null);
  const firstInput = useRef<HTMLInputElement>(null);
  const id = useId();
  const ids = Object.fromEntries(
    ["full_name", "date_of_birth", "sex", "relationship", "agree", "consent", "status"].map((name) => [name, `${id}-${name}`]),
  );

  useEffect(
    () => patientApi.setUnauthenticatedHandler(() => router.push(`${localePath(locale, "/login")}?next=%2Ffamily`)),
    [locale, router],
  );

  const consent = draft.date_of_birth !== "" && draft.date_of_birth <= today ? consentFor(draft.date_of_birth, today, consentTexts) : undefined;
  const set = <K extends keyof MemberDraft>(name: K, value: MemberDraft[K]) => {
    key.current = null;
    setDraft((current) => ({ ...current, [name]: value }));
  };

  async function submit() {
    setAdded(null);
    setFormProblem(null);
    const found = draftProblems(draft, today);
    if (consent === undefined && found.date_of_birth === undefined) {
      setFormProblem(texts.problems.no_consent_text);
      return;
    }
    setFieldProblems(found);
    if (Object.keys(found).length > 0 || consent === undefined) {
      document.getElementById(ids[Object.keys(found)[0] ?? "full_name"])?.focus();
      return;
    }
    key.current ??= crypto.randomUUID();
    setBusy(true);
    try {
      const member = await patientApi.apiRequest("/family", addedSchema, {
        method: "POST",
        idempotencyKey: key.current,
        body: {
          full_name: draft.full_name.trim(),
          date_of_birth: draft.date_of_birth,
          sex: draft.sex,
          relationship: draft.relationship,
          notice_version_id: consent.notice_version_id,
        },
      });
      key.current = null;
      setDraft(empty);
      setAdded(member.full_name);
      firstInput.current?.focus();
      router.refresh();
    } catch (error) {
      if (!isApiError(error)) {
        setFormProblem(problems.UNKNOWN);
        throw error;
      }
      const refusal = refusalProblems(error);
      setFieldProblems(refusal.fields);
      if (refusal.form !== null) setFormProblem(texts.problems[refusal.form]);
      else if (Object.keys(refusal.fields).length === 0) setFormProblem(problemText(problems, error.code));
      // A changed consent text: show the new one, which the person must read and agree to again.
      if (refusal.form === "consent_changed") {
        set("agree", false);
        router.refresh();
      }
    } finally {
      setBusy(false);
    }
  }

  const describedBy = (name: FieldName, hint?: string) =>
    [hint, fieldProblems[name] && `${ids[name]}-problem`].filter(Boolean).join(" ") || undefined;
  const problemOf = (name: FieldName) =>
    fieldProblems[name] && (
      <p id={`${ids[name]}-problem`} className="text-body-sm font-medium text-destructive">
        {texts.problems[fieldProblems[name]]}
      </p>
    );
  const label = "block font-medium";
  const select =
    "h-12 w-full max-w-sm rounded-md border border-input bg-card px-3 text-base outline-none focus-visible:border-ring focus-visible:ring-4 focus-visible:ring-ring/25 aria-invalid:border-destructive";

  return (
    <form
      noValidate
      aria-labelledby={`${id}-title`}
      className="space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <h2 id={`${id}-title`} className="text-title font-medium">
        {texts.add}
      </h2>
      <div className="space-y-2">
        <label htmlFor={ids.full_name} className={label}>
          {texts.fullName}
        </label>
        <p id={`${ids.full_name}-hint`} className="text-body-sm text-muted-foreground">
          {texts.fullNameHint}
        </p>
        <Input
          ref={firstInput}
          id={ids.full_name}
          autoComplete="off"
          maxLength={NAME_MAX * 2}
          value={draft.full_name}
          onChange={(event) => set("full_name", event.target.value)}
          aria-invalid={fieldProblems.full_name ? true : undefined}
          aria-describedby={describedBy("full_name", `${ids.full_name}-hint`)}
          className="h-12 max-w-sm"
        />
        {problemOf("full_name")}
      </div>
      <div className="space-y-2">
        <label htmlFor={ids.date_of_birth} className={label}>
          {texts.dateOfBirth}
        </label>
        <Input
          id={ids.date_of_birth}
          type="date"
          max={today}
          value={draft.date_of_birth}
          onChange={(event) => set("date_of_birth", event.target.value)}
          aria-invalid={fieldProblems.date_of_birth ? true : undefined}
          aria-describedby={describedBy("date_of_birth")}
          className="h-12 max-w-56"
        />
        {problemOf("date_of_birth")}
      </div>
      <fieldset className="space-y-2" aria-describedby={describedBy("sex")}>
        <legend className={label}>{texts.sex}</legend>
        <div className="flex flex-wrap gap-x-5">
          {SEXES.map((sex, index) => (
            <label key={sex} className="flex min-h-11 items-center gap-2">
              <input
                id={index === 0 ? ids.sex : undefined}
                type="radio"
                name={`${id}-sex`}
                value={sex}
                checked={draft.sex === sex}
                onChange={() => set("sex", sex)}
                className="size-5 accent-primary"
              />
              {texts.sexes[sex]}
            </label>
          ))}
        </div>
        {problemOf("sex")}
      </fieldset>
      <div className="space-y-2">
        <label htmlFor={ids.relationship} className={label}>
          {texts.relationship}
        </label>
        <select
          id={ids.relationship}
          value={draft.relationship}
          onChange={(event) => set("relationship", event.target.value)}
          aria-invalid={fieldProblems.relationship ? true : undefined}
          aria-describedby={describedBy("relationship")}
          className={select}
        >
          <option value="" disabled>
            —
          </option>
          {relationships.map(({ code, label: name }) => (
            <option key={code} value={code}>
              {name}
            </option>
          ))}
        </select>
        {problemOf("relationship")}
      </div>
      {consent && (
        <section aria-labelledby={ids.consent} className="space-y-3 rounded-lg border bg-muted/40 p-4">
          <h3 id={ids.consent} className="font-medium">
            {texts.consent}
          </h3>
          <p lang={languageOf(consent.body_text) ?? consent.locale} className="whitespace-pre-line text-body-sm">
            {consent.body_text}
          </p>
          <label className="flex min-h-11 items-start gap-3">
            <input
              id={ids.agree}
              type="checkbox"
              checked={draft.agree}
              onChange={(event) => set("agree", event.target.checked)}
              aria-invalid={fieldProblems.agree ? true : undefined}
              aria-describedby={describedBy("agree")}
              className="mt-0.5 size-5 shrink-0 accent-primary"
            />
            <span>{consent.kind === "guardian_consent" ? texts.agreeChild : texts.agreeAdult}</span>
          </label>
          {problemOf("agree")}
        </section>
      )}
      {formProblem && (
        <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 font-medium">
          {formProblem}
        </p>
      )}
      <p id={ids.status} role="status" className="font-medium empty:hidden">
        {added && `${texts.added} ${added}`}
      </p>
      <button
        type="submit"
        disabled={busy}
        aria-busy={busy}
        className={cn(buttonVariants({ size: "lg" }), "h-auto min-h-12 w-full whitespace-normal sm:w-auto")}
      >
        {texts.save}
      </button>
    </form>
  );
}
