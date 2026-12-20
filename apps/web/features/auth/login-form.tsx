"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { login } from "@/lib/api/endpoints";
import { startSignIn, type CodeSent } from "@/lib/api/identity";
import type { Session } from "@/lib/api/schemas";
import { queryKeys } from "@/lib/query";
import { loginSchema, type LoginForm as LoginValues } from "@/lib/validation/forms";
import { ApiError, toApiError } from "@slotsense/api-client/errors";
import { safeNextPath } from "@slotsense/api-client/navigation";
import { Button } from "@slotsense/ui/button";
import { Field, FieldError, FieldGroup, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";

import { CodeForm } from "./code-form";
import { PasswordInput } from "./password-input";
import { SignInAlert, SignInNote } from "./sign-in-alert";
import { arrivalNote, loginErrorMessage } from "./sign-in-messages";

export { loginErrorMessage } from "./sign-in-messages";

type CodeStep = { email: string; sent: CodeSent; at: number };

const isEmail = (account: string) => account.includes("@");

/**
 * One field for both kinds of account: a work email continues with a code, a Phase 1 username signs in
 * directly until the hospital has moved to emails.
 */
export function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const [step, setStep] = useState<CodeStep | null>(null);
  const [note, setNote] = useState<{ title: string; body: string } | null>(() => arrivalNote(searchParams.get("reason")));

  const form = useForm<LoginValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { username: "", password: "" },
  });

  const open = (session: Session) => {
    // Data of the person who used this browser before must not flash up for the next one.
    queryClient.clear();
    queryClient.setQueryData(queryKeys.session, session);
    router.replace(safeNextPath(searchParams.get("next")));
  };

  const mutation = useMutation({
    mutationFn: async ({ username, password }: LoginValues) => {
      const account = username.trim();
      if (!isEmail(account)) return { session: await login(account, password) };
      const sent = await startSignIn(account, password);
      return { step: { email: account, sent, at: Date.now() } };
    },
    onSuccess: (result) => {
      if (result.session) return open(result.session);
      form.resetField("password");
      setStep(result.step);
    },
    onError: () => {
      form.resetField("password");
      form.setFocus("password");
    },
  });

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
          setNote(ended ? { title: "That sign-in has ended", body: "Enter your email and password again to get a new code." } : null);
        }}
      />
    );
  }

  const error: ApiError | null = mutation.error ? toApiError(mutation.error) : null;
  const tried = mutation.variables?.username ?? "";
  const { errors } = form.formState;
  const opening = mutation.isSuccess && mutation.data.session !== undefined;

  return (
    <form noValidate onSubmit={form.handleSubmit((values) => mutation.mutate(values))} className="flex flex-col gap-5">
      {error ? (
        <SignInAlert message={loginErrorMessage(error, new Date(), isEmail(tried) ? "email" : "username")} error={error} />
      ) : note ? (
        <SignInNote {...note} />
      ) : null}

      <FieldGroup>
        <Field data-invalid={!!errors.username}>
          <FieldLabel htmlFor="username">Work email or username</FieldLabel>
          <Input
            id="username"
            autoComplete="username"
            autoCapitalize="none"
            inputMode="email"
            spellCheck={false}
            aria-invalid={!!errors.username}
            aria-describedby={errors.username ? "username-error" : undefined}
            {...form.register("username")}
          />
          <FieldError id="username-error" errors={[errors.username]} />
        </Field>

        <Field data-invalid={!!errors.password}>
          <FieldLabel htmlFor="password">Password</FieldLabel>
          <PasswordInput
            id="password"
            autoComplete="current-password"
            aria-invalid={!!errors.password}
            aria-describedby={errors.password ? "password-error" : undefined}
            {...form.register("password")}
          />
          <FieldError id="password-error" errors={[errors.password]} />
        </Field>
      </FieldGroup>

      <Button type="submit" size="lg" disabled={mutation.isPending || opening}>
        {mutation.isPending || opening ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
        {opening ? "Opening today's schedule…" : "Sign in"}
      </Button>
    </form>
  );
}
