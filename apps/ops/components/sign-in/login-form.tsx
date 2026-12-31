"use client";

import { toApiError } from "@slotsense/api-client/errors";
import { safeNextPath } from "@slotsense/api-client/navigation";
import { Button } from "@slotsense/ui/button";
import { Field, FieldError, FieldGroup, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useRef, useState, type FormEvent } from "react";

import { SESSION_QUERY_KEY, type OperatorSession } from "@/lib/ops-client";
import { startSignIn, type CodeSent } from "@/lib/sign-in";

import { CodeForm } from "./code-form";
import { PasswordInput } from "./password-input";
import { SignInAlert, SignInNote } from "./sign-in-alert";
import { loginErrorMessage } from "./sign-in-messages";

type CodeStep = { email: string; sent: CodeSent; at: number };
type Problems = { email?: string; password?: string };

const ENDED_NOTE = { title: "That sign-in has ended", body: "Enter your email and password again to get a new code." };

function check(email: string, password: string): Problems {
  const problems: Problems = {};
  if (!email) problems.email = "Enter your work email";
  else if (!/^[^\s@]+@[^\s@]+$/.test(email)) problems.email = "Enter an email address, like name@slotsense.ai";
  if (!password) problems.password = "Enter your password";
  return problems;
}

/** Email and password first; a code from the email then opens the session (D-69). */
export function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const emailRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [problems, setProblems] = useState<Problems>({});
  const [step, setStep] = useState<CodeStep | null>(null);
  const [note, setNote] = useState<typeof ENDED_NOTE | null>(null);

  const open = (session: OperatorSession) => {
    // Nothing the previous operator of this browser saw may flash up for the next one.
    queryClient.clear();
    queryClient.setQueryData(SESSION_QUERY_KEY, session);
    router.replace(safeNextPath(searchParams.get("next")));
  };

  const mutation = useMutation({
    mutationFn: async (account: { email: string; password: string }) => ({
      email: account.email,
      sent: await startSignIn(account.email, account.password),
      at: Date.now(),
    }),
    onSuccess: (next) => {
      setPassword("");
      setStep(next);
    },
    onError: () => {
      setPassword("");
      passwordRef.current?.focus();
    },
  });

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const account = { email: email.trim(), password };
    const found = check(account.email, account.password);
    setProblems(found);
    if (found.email) return emailRef.current?.focus();
    if (found.password) return passwordRef.current?.focus();
    setNote(null);
    mutation.mutate(account);
  };

  if (step) {
    return (
      <CodeForm
        email={step.email}
        sent={step.sent}
        receivedAt={step.at}
        onSignedIn={open}
        onStartAgain={(ended) => {
          setStep(null);
          mutation.reset();
          setNote(ended ? ENDED_NOTE : null);
        }}
      />
    );
  }

  const error = mutation.error ? toApiError(mutation.error) : null;

  return (
    <form noValidate onSubmit={submit} className="flex flex-col gap-5">
      {error ? <SignInAlert message={loginErrorMessage(error)} error={error} /> : note ? <SignInNote {...note} /> : null}

      <FieldGroup>
        <Field data-invalid={!!problems.email}>
          <FieldLabel htmlFor="email">Work email</FieldLabel>
          <Input
            ref={emailRef}
            id="email"
            value={email}
            autoComplete="username"
            autoCapitalize="none"
            inputMode="email"
            spellCheck={false}
            maxLength={254}
            aria-invalid={!!problems.email}
            aria-describedby={problems.email ? "email-error" : undefined}
            onChange={(event) => {
              setEmail(event.target.value);
              setProblems((current) => ({ ...current, email: undefined }));
            }}
          />
          <FieldError id="email-error" errors={problems.email ? [{ message: problems.email }] : undefined} />
        </Field>

        <Field data-invalid={!!problems.password}>
          <FieldLabel htmlFor="password">Password</FieldLabel>
          <PasswordInput
            ref={passwordRef}
            id="password"
            value={password}
            autoComplete="current-password"
            maxLength={256}
            aria-invalid={!!problems.password}
            aria-describedby={problems.password ? "password-error" : undefined}
            onChange={(event) => {
              setPassword(event.target.value);
              setProblems((current) => ({ ...current, password: undefined }));
            }}
          />
          <FieldError id="password-error" errors={problems.password ? [{ message: problems.password }] : undefined} />
        </Field>
      </FieldGroup>

      <Button type="submit" size="lg" disabled={mutation.isPending}>
        {mutation.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
        {mutation.isPending ? "Checking…" : "Email me a code"}
      </Button>
    </form>
  );
}
