"use client";

import { isApiError } from "@slotsense/api-client/errors";
import { localePath, type Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { cn } from "@slotsense/ui/utils";
import { useEffect, useId, useRef, useState } from "react";
import { z } from "zod";

import { patientApi } from "@/lib/browser-api";
import { problemText } from "@/lib/problem-text";

/** POST /otp/challenges (`ChallengeOut`): seconds, so a phone with a wrong clock still counts correctly. */
const challengeSchema = z.object({
  challenge_id: z.string(),
  expires_in_seconds: z.number(),
  channel: z.enum(["whatsapp", "sms"]),
  destination_last4: z.string(),
});
type Challenge = z.infer<typeof challengeSchema>;
const signedInSchema = z.object({ csrf_token: z.string().min(1) });

const SMS_AFTER_MS = 30_000; // frontend LLD 12.9: SMS when the patient asks after 30 seconds
const CODE = /^\d{6}$/;

/** Ten digits of an Indian mobile number, with or without +91 or a leading 0; the API checks the rest. */
export function tenDigits(raw: string): string | null {
  const digits = raw.replace(/[\s().-]/g, "");
  const match = /^(?:\+91|91|0)?(\d{10})$/.exec(digits);
  return match ? match[1] : null;
}

interface SignInFormProps {
  locale: Locale;
  texts: Messages["patient"]["signIn"];
  problems: Messages["problems"];
  /** A page of this site, chosen on the server. */
  next: string;
}

type Shown = { message: string; detail?: string } | null;

export function SignInForm({ locale, texts, problems, next }: SignInFormProps) {
  const [phone, setPhone] = useState("");
  const [challenge, setChallenge] = useState<Challenge | null>(null);
  const [code, setCode] = useState("");
  const [smsReady, setSmsReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Shown>(null);
  const [field, setField] = useState<"phone" | "code" | null>(null);
  const codeInput = useRef<HTMLInputElement>(null);
  const ids = { phone: useId(), code: useId(), hint: useId(), problem: useId() };

  useEffect(() => {
    if (challenge === null || challenge.channel === "sms") return;
    const timer = setTimeout(() => setSmsReady(true), SMS_AFTER_MS);
    return () => clearTimeout(timer);
  }, [challenge]);

  useEffect(() => {
    if (challenge !== null) codeInput.current?.focus();
  }, [challenge]);

  function show(error: unknown) {
    if (!isApiError(error)) {
      refuse(null, problems.UNKNOWN);
      throw error;
    }
    const details = error.details;
    const fieldOf = error.fieldProblems[0]?.pointer;
    if (fieldOf === "/phone") return refuse("phone", texts.phoneInvalid);
    if (fieldOf === "/code") return refuse("code", texts.codeInvalid);
    const message = problemText(problems, error.code);
    if (error.code === "OTP_INVALID" && typeof details.attempts_left === "number") {
      return refuse("code", message, `${texts.triesLeft} ${details.attempts_left}`);
    }
    if (error.code === "OTP_LOCKED" && typeof details.retry_after_seconds === "number") {
      const minutes = Math.max(1, Math.ceil(details.retry_after_seconds / 60));
      const wait = new Intl.NumberFormat(locale, { style: "unit", unit: "minute", unitDisplay: "long" }).format(minutes);
      return refuse(null, message, `${texts.waitFor} ${wait}`);
    }
    refuse(error.code === "OTP_INVALID" || error.code === "OTP_EXPIRED" ? "code" : null, message);
  }

  function refuse(where: "phone" | "code" | null, message: string, detail?: string) {
    setField(where);
    setProblem({ message, detail });
  }

  async function send(channel: "whatsapp" | "sms") {
    const number = tenDigits(phone);
    if (number === null) return refuse("phone", texts.phoneInvalid);
    setBusy(true);
    setProblem(null);
    try {
      const sent = await patientApi.apiRequest("/otp/challenges", challengeSchema, {
        method: "POST",
        body: { phone: number, channel },
        csrf: false,
        redirectOn401: false,
      });
      setCode("");
      setSmsReady(false);
      setChallenge(sent);
    } catch (error) {
      show(error);
    } finally {
      setBusy(false);
    }
  }

  async function verify() {
    if (challenge === null) return;
    if (!CODE.test(code)) return refuse("code", texts.codeInvalid);
    setBusy(true);
    setProblem(null);
    try {
      const session = await patientApi.apiRequest(`/otp/challenges/${challenge.challenge_id}/verify`, signedInSchema, {
        method: "POST",
        body: { phone: tenDigits(phone), code },
        csrf: false,
        redirectOn401: false,
      });
      patientApi.setCsrfToken(session.csrf_token);
      // A whole new page: the server renders the signed-in pages with the cookie the API has just set.
      window.location.assign(localePath(locale, next));
    } catch (error) {
      show(error);
      setBusy(false);
    }
  }

  const alert = problem && (
    <div id={ids.problem} role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3">
      <p className="font-medium">{problem.message}</p>
      {problem.detail && <p className="tabular text-body-sm">{problem.detail}</p>}
    </div>
  );
  const submit = cn(buttonVariants({ size: "lg" }), "h-auto min-h-12 w-full whitespace-normal sm:w-auto");
  const invalid = (which: "phone" | "code") => (field === which && problem !== null ? true : undefined);

  if (challenge === null) {
    return (
      <form
        noValidate
        className="space-y-5"
        onSubmit={(event) => {
          event.preventDefault();
          void send("whatsapp");
        }}
      >
        <div className="space-y-2">
          <label htmlFor={ids.phone} className="block font-medium">
            {texts.phone}
          </label>
          <p id={ids.hint} className="text-body-sm text-muted-foreground">
            {texts.phoneHint}
          </p>
          <Input
            id={ids.phone}
            name="phone"
            type="tel"
            inputMode="tel"
            autoComplete="tel-national"
            maxLength={16}
            required
            value={phone}
            onChange={(event) => setPhone(event.target.value)}
            aria-invalid={invalid("phone")}
            aria-describedby={problem ? `${ids.hint} ${ids.problem}` : ids.hint}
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

  return (
    <form
      noValidate
      className="space-y-5"
      onSubmit={(event) => {
        event.preventDefault();
        void verify();
      }}
    >
      <p>
        {challenge.channel === "sms" ? texts.sentSms : texts.sentWhatsapp}{" "}
        <span className="tabular font-medium">••••••{challenge.destination_last4}</span>
      </p>
      <div className="space-y-2">
        <label htmlFor={ids.code} className="block font-medium">
          {texts.code}
        </label>
        <Input
          ref={codeInput}
          id={ids.code}
          name="code"
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          pattern="[0-9]*"
          maxLength={6}
          required
          value={code}
          onChange={(event) => setCode(event.target.value.replace(/\D/g, ""))}
          aria-invalid={invalid("code")}
          aria-describedby={problem ? ids.problem : undefined}
          className="h-12 max-w-40 text-center text-lg tracking-[0.3em] tabular"
        />
      </div>
      {alert}
      <button type="submit" disabled={busy} aria-busy={busy} className={submit}>
        {busy ? texts.working : texts.verify}
      </button>
      <div className="space-y-1 border-t pt-4 text-body-sm">
        {challenge.channel === "whatsapp" && (
          <p className="flex flex-wrap items-center gap-x-2">
            {texts.notReceived}
            <button
              type="button"
              disabled={!smsReady || busy}
              onClick={() => void send("sms")}
              className="min-h-11 font-medium text-link underline underline-offset-4 disabled:text-muted-foreground disabled:no-underline"
            >
              {texts.smsInstead}
            </button>
          </p>
        )}
        <button
          type="button"
          onClick={() => {
            setChallenge(null);
            setProblem(null);
          }}
          className="min-h-11 font-medium text-link underline underline-offset-4"
        >
          {texts.otherNumber}
        </button>
      </div>
    </form>
  );
}
