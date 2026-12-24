"use client";

import { isApiError } from "@slotsense/api-client/errors";
import { localePath, type Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { cn } from "@slotsense/ui/utils";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { z } from "zod";

import { tenDigits } from "@/features/sign-in/sign-in-form";
import { patientApi } from "@/lib/browser-api";
import { problemText } from "@/lib/problem-text";

/** POST /family/claims: the code, and the consent text the claimant agrees to by claiming (E06-S06). */
const startedSchema = z.object({
  challenge: z.object({
    challenge_id: z.string(),
    expires_in_seconds: z.number(),
    channel: z.enum(["whatsapp", "sms"]),
    destination_last4: z.string(),
  }),
  consent_text: z.object({ notice_version_id: z.string(), body_text: z.string() }).nullable(),
});
type Started = z.infer<typeof startedSchema>;
/** POST /family/claims/{id}/verify: the claim opened, waiting out its dispute window (D-92). */
const openedSchema = z.object({ claim_id: z.string(), completes_at: z.string(), time_zone: z.string() });

const CODE = /^\d{6}$/;

type Field = "phone" | "code" | "full_name" | "date_of_birth" | "agree";

interface ClaimFormProps {
  locale: Locale;
  texts: Messages["patient"]["claim"];
  problems: Messages["problems"];
  today: string;
}

/** The claimant's own number, its code, then the exact name and date of birth their family entered. */
export function ClaimForm({ locale, texts, problems, today }: ClaimFormProps) {
  const [phone, setPhone] = useState("");
  const [started, setStarted] = useState<Started | null>(null);
  const [draft, setDraft] = useState({ code: "", full_name: "", date_of_birth: "", agree: false });
  const [keep, setKeep] = useState({ share_history: false, caregiver_reminders: false });
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<{ field: Field | null; message: string } | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const first = useRef<HTMLInputElement>(null);
  const ids = {
    phone: useId(),
    code: useId(),
    full_name: useId(),
    date_of_birth: useId(),
    agree: useId(),
    problem: useId(),
  };

  useEffect(() => {
    if (started !== null) first.current?.focus();
  }, [started]);

  function refuse(field: Field | null, message: string) {
    setProblem({ field, message });
  }

  function show(error: unknown) {
    if (!isApiError(error)) {
      refuse(null, problems.UNKNOWN);
      throw error;
    }
    const known: Record<string, string> = texts.problems;
    const reason = typeof error.details.reason === "string" ? error.details.reason : undefined;
    const fieldCode = error.fieldProblems[0]?.code;
    for (const key of [fieldCode, reason, error.code]) {
      if (key !== undefined && Object.hasOwn(known, key)) return refuse(null, known[key]);
    }
    if (error.fieldProblems[0]?.pointer === "/phone") return refuse("phone", texts.problems.phone);
    refuse(error.code === "OTP_INVALID" || error.code === "OTP_EXPIRED" ? "code" : null, problemText(problems, error.code));
  }

  async function send() {
    const number = tenDigits(phone);
    if (number === null) return refuse("phone", texts.problems.phone);
    setBusy(true);
    setProblem(null);
    try {
      const sent = await patientApi.apiRequest(`/family/claims?locale=${locale}`, startedSchema, {
        method: "POST",
        body: { phone: number },
        csrf: false,
        redirectOn401: false,
      });
      setStarted(sent);
    } catch (error) {
      show(error);
    } finally {
      setBusy(false);
    }
  }

  async function claim() {
    if (started === null || started.consent_text === null) return;
    if (!CODE.test(draft.code)) return refuse("code", texts.problems.code);
    if (draft.full_name.trim() === "") return refuse("full_name", texts.problems.required);
    if (draft.date_of_birth === "") return refuse("date_of_birth", texts.problems.required);
    if (!draft.agree) return refuse("agree", texts.problems.agree);
    setBusy(true);
    setProblem(null);
    try {
      const opened = await patientApi.apiRequest(`/family/claims/${started.challenge.challenge_id}/verify`, openedSchema, {
        method: "POST",
        body: {
          phone: tenDigits(phone),
          code: draft.code,
          full_name: draft.full_name,
          date_of_birth: draft.date_of_birth,
          notice_version_id: started.consent_text.notice_version_id,
          ...keep,
        },
        csrf: false,
        redirectOn401: false,
      });
      setDone(
        new Intl.DateTimeFormat(`${locale}-IN`, { dateStyle: "medium", timeStyle: "short", timeZone: opened.time_zone }).format(
          new Date(opened.completes_at),
        ),
      );
    } catch (error) {
      show(error);
    } finally {
      setBusy(false);
    }
  }

  const alert = problem && (
    <div id={ids.problem} role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3">
      <p className="font-medium">{problem.message}</p>
    </div>
  );
  const submit = cn(buttonVariants({ size: "lg" }), "h-auto min-h-12 w-full whitespace-normal sm:w-auto");
  const invalid = (field: Field) => (problem?.field === field ? true : undefined);
  const describedBy = (field: Field) => (problem?.field === field ? ids.problem : undefined);

  if (done !== null) {
    return (
      <div role="status" className="space-y-4">
        <p className="font-medium">{texts.done.replace("{until}", done)}</p>
        <Link href={localePath(locale, "/login")} className={submit}>
          {texts.signIn}
        </Link>
      </div>
    );
  }

  if (started === null) {
    return (
      <form
        noValidate
        className="space-y-5"
        onSubmit={(event) => {
          event.preventDefault();
          void send();
        }}
      >
        <div className="space-y-2">
          <label htmlFor={ids.phone} className="block font-medium">
            {texts.phone}
          </label>
          <Input
            id={ids.phone}
            type="tel"
            inputMode="tel"
            autoComplete="tel-national"
            maxLength={16}
            value={phone}
            onChange={(event) => setPhone(event.target.value)}
            aria-invalid={invalid("phone")}
            aria-describedby={describedBy("phone")}
            className="h-12 max-w-xs text-lg tabular"
          />
        </div>
        {alert}
        <button type="submit" disabled={busy} aria-busy={busy} className={submit}>
          {busy ? texts.working : texts.send}
        </button>
      </form>
    );
  }

  if (started.consent_text === null) {
    return <p role="status">{texts.noConsentText}</p>;
  }

  return (
    <form
      noValidate
      className="space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        void claim();
      }}
    >
      <p>
        {texts.sent} <span className="tabular font-medium">••••••{started.challenge.destination_last4}</span>
      </p>
      <div className="space-y-2">
        <label htmlFor={ids.code} className="block font-medium">
          {texts.code}
        </label>
        <Input
          ref={first}
          id={ids.code}
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={6}
          value={draft.code}
          onChange={(event) => setDraft({ ...draft, code: event.target.value.replace(/\D/g, "") })}
          aria-invalid={invalid("code")}
          aria-describedby={describedBy("code")}
          className="h-12 max-w-40 text-center text-lg tracking-[0.3em] tabular"
        />
      </div>
      <div className="space-y-2">
        <label htmlFor={ids.full_name} className="block font-medium">
          {texts.fullName}
        </label>
        <Input
          id={ids.full_name}
          autoComplete="name"
          maxLength={200}
          value={draft.full_name}
          onChange={(event) => setDraft({ ...draft, full_name: event.target.value })}
          aria-invalid={invalid("full_name")}
          aria-describedby={describedBy("full_name")}
          className="h-12"
        />
      </div>
      <div className="space-y-2">
        <label htmlFor={ids.date_of_birth} className="block font-medium">
          {texts.dateOfBirth}
        </label>
        <Input
          id={ids.date_of_birth}
          type="date"
          max={today}
          value={draft.date_of_birth}
          onChange={(event) => setDraft({ ...draft, date_of_birth: event.target.value })}
          aria-invalid={invalid("date_of_birth")}
          aria-describedby={describedBy("date_of_birth")}
          className="h-12 max-w-56"
        />
      </div>
      <fieldset className="space-y-3">
        <legend className="font-medium">{texts.consent}</legend>
        <p className="max-h-48 overflow-y-auto whitespace-pre-line rounded-md border p-3 text-body-sm">
          {started.consent_text.body_text}
        </p>
        <div className="flex items-start gap-3">
          <input
            id={ids.agree}
            type="checkbox"
            checked={draft.agree}
            onChange={(event) => setDraft({ ...draft, agree: event.target.checked })}
            aria-invalid={invalid("agree")}
            aria-describedby={describedBy("agree")}
            className="mt-0.5 size-5 shrink-0 accent-primary"
          />
          <label htmlFor={ids.agree}>{texts.agree}</label>
        </div>
      </fieldset>
      {(["share_history", "caregiver_reminders"] as const).map((choice) => (
        <label key={choice} className="flex items-start gap-3">
          <input
            type="checkbox"
            checked={keep[choice]}
            onChange={(event) => setKeep({ ...keep, [choice]: event.target.checked })}
            className="mt-0.5 size-5 shrink-0 accent-primary"
          />
          <span>{choice === "share_history" ? texts.shareHistory : texts.caregiverReminders}</span>
        </label>
      ))}
      {alert}
      <button type="submit" disabled={busy} aria-busy={busy} className={submit}>
        {busy ? texts.working : texts.submit}
      </button>
    </form>
  );
}
