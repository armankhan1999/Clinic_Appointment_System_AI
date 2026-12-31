"use client";

import { toApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Field, FieldDescription, FieldError, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";
import { useMutation } from "@tanstack/react-query";
import { ArrowLeft, LoaderCircle, MailCheck } from "lucide-react";
import { useEffect, useState } from "react";

import type { OperatorSession } from "@/lib/ops-client";
import { finishSignIn, resendCode, type CodeSent } from "@/lib/sign-in";

import { SignInAlert } from "./sign-in-alert";
import { codeErrorMessage } from "./sign-in-messages";

const CODE_DIGITS = 6;

/** Whole seconds until `deadline`, counted by the browser's own clock: the server sends durations. */
function useSecondsUntil(deadline: number): number {
  const [now, setNow] = useState(() => Date.now());
  const left = Math.max(0, Math.ceil((deadline - now) / 1000));
  useEffect(() => {
    if (left === 0) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [left]);
  return left;
}

/** The second step: the six digits from the email. */
export function CodeForm({
  email,
  sent: first,
  receivedAt,
  onSignedIn,
  onStartAgain,
}: {
  email: string;
  sent: CodeSent;
  receivedAt: number;
  onSignedIn: (session: OperatorSession) => void;
  /** `ended`: the attempt is over on the server, so the password is needed again. */
  onStartAgain: (ended: boolean) => void;
}) {
  const [code, setCode] = useState("");
  const [missing, setMissing] = useState(false);
  const [latest, setLatest] = useState({ sent: first, at: receivedAt, again: false });
  const wait = useSecondsUntil(latest.at + latest.sent.resend_in_seconds * 1000);
  const minutes = Math.max(1, Math.round(latest.sent.expires_in_seconds / 60));

  const giveUpIfEnded = (error: unknown) => {
    if (toApiError(error).code === "LOGIN_STATE_INVALID") onStartAgain(true);
  };
  const verify = useMutation({
    mutationFn: (digits: string) => finishSignIn(latest.sent.attempt_id, digits),
    onSuccess: onSignedIn,
    onError: (error) => {
      setCode("");
      document.getElementById("code")?.focus();
      giveUpIfEnded(error);
    },
  });
  const resend = useMutation({
    mutationFn: () => resendCode(latest.sent.attempt_id),
    onSuccess: (sent) => {
      verify.reset();
      setLatest({ sent, at: Date.now(), again: true });
      document.getElementById("code")?.focus();
    },
    onError: giveUpIfEnded,
  });

  const busy = verify.isPending || verify.isSuccess;
  const failed = verify.error ?? resend.error;
  const error = failed ? toApiError(failed) : null;
  const message = error ? codeErrorMessage(error) : null;

  const submit = (digits: string) => {
    setMissing(digits.length !== CODE_DIGITS);
    if (digits.length !== CODE_DIGITS || busy) return;
    resend.reset();
    verify.mutate(digits);
  };

  return (
    <form
      noValidate
      className="flex flex-col gap-5"
      onSubmit={(event) => {
        event.preventDefault();
        submit(code);
      }}
    >
      <div className="flex gap-3">
        <MailCheck aria-hidden className="mt-0.5 size-5 shrink-0 text-primary" />
        <div className="min-w-0 space-y-1">
          <h3 className="font-semibold">Check your email</h3>
          <p role="status" className="text-body-sm break-words text-muted-foreground">
            {latest.again ? "A new code is on its way to " : "We sent a code to "}
            <span className="font-medium text-foreground">{email}</span>
            {latest.again ? ". The earlier one no longer works." : `. It works for ${minutes} minutes.`}
          </p>
        </div>
      </div>

      {message && error ? <SignInAlert message={message} error={error} /> : null}

      <Field data-invalid={missing}>
        <FieldLabel htmlFor="code">Code from the email</FieldLabel>
        <Input
          id="code"
          value={code}
          autoFocus
          inputMode="numeric"
          autoComplete="one-time-code"
          className="tabular tracking-[0.35em]"
          aria-invalid={missing}
          aria-describedby={missing ? "code-hint code-error" : "code-hint"}
          disabled={busy}
          onChange={(event) => {
            // A pasted code may carry spaces or the words around it; only its digits count.
            setCode(event.target.value.replace(/\D/g, "").slice(0, CODE_DIGITS));
            setMissing(false);
          }}
        />
        <FieldDescription id="code-hint">Six digits. You can paste it.</FieldDescription>
        <FieldError id="code-error" errors={missing ? [{ message: "Enter all six digits" }] : undefined} />
      </Field>

      <Button type="submit" size="lg" disabled={busy}>
        {busy ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
        {verify.isSuccess ? "Opening the console…" : "Sign in"}
      </Button>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <Button type="button" variant="ghost" disabled={busy} onClick={() => onStartAgain(false)}>
          <ArrowLeft aria-hidden />
          Use another account
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={busy || wait > 0 || resend.isPending}
          onClick={() => resend.mutate()}
        >
          {resend.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
          {wait > 0 ? <span className="tabular">New code in {wait} s</span> : "Send a new code"}
        </Button>
      </div>
    </form>
  );
}
