"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";

import { InlineError, LoadingState } from "@/components/states";
import { acceptInvitation, lookAtInvitation } from "@/lib/api/identity";
import { STAFF_PASSWORD_MIN, staffPasswordResetSchema, type StaffPasswordResetForm } from "@/lib/validation/forms";
import { isOutcomeUnknown, toApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";

import { PasswordInput } from "./password-input";
import { SignInNote } from "./sign-in-alert";

// Read once per page load. Next.js turns the address change below into a router update that mounts this page again,
// and the new mount finds the "#" part gone; accepting ends with a full load, which clears this.
let linkToken: string | undefined;

function takeLinkToken(): string {
  if (linkToken === undefined) {
    linkToken = window.location.hash.slice(1);
    if (linkToken) window.history.replaceState(null, "", window.location.pathname);
  }
  return linkToken;
}

/** Takes the token out of the address bar at once, so it does not stay in the history or in a screenshot. */
function useTokenFromLink(): string | null | undefined {
  const [token, setToken] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    const found = takeLinkToken();
    // Read once after hydration: the server never sees the part behind the "#".
    const timer = setTimeout(() => setToken((known) => known ?? (found || null)), 0);
    return () => clearTimeout(timer);
  }, []);
  return token;
}

function InvitationEnded() {
  return (
    <SignInNote
      title="This invitation has ended"
      body="The link was used, replaced by a newer one, or is older than 7 days. Ask your admin for a new invitation."
    />
  );
}

export function AcceptInvitation() {
  const token = useTokenFromLink();
  const invitation = useQuery({
    queryKey: ["invitation"],
    queryFn: () => lookAtInvitation(token ?? ""),
    enabled: typeof token === "string",
    staleTime: Number.POSITIVE_INFINITY,
    refetchOnWindowFocus: false,
  });
  const form = useForm<StaffPasswordResetForm>({ resolver: zodResolver(staffPasswordResetSchema), defaultValues: { password: "", confirmPassword: "" } });
  const accept = useMutation({
    mutationFn: ({ password }: StaffPasswordResetForm) => acceptInvitation(token ?? "", password),
    // A full load, so neither the token nor the password stays in this page's memory.
    onSuccess: () => window.location.replace("/login?reason=invited"),
  });

  if (token === null) return <InvitationEnded />;
  if (token === undefined || invitation.isPending) return <LoadingState label="Opening your invitation" rows={3} />;
  const ended = [invitation.error, accept.error].some((error) => error && toApiError(error).code === "INVITATION_INVALID");
  if (ended) return <InvitationEnded />;
  if (invitation.isError) {
    return (
      <div className="flex flex-col gap-4">
        <InlineError title="Couldn't open your invitation" error={invitation.error} />
        <Button variant="outline" onClick={() => void invitation.refetch()}>
          Try again
        </Button>
      </div>
    );
  }

  const { hospital, display_name, email } = invitation.data;
  const { errors } = form.formState;
  const busy = accept.isPending || accept.isSuccess;
  return (
    <form noValidate className="flex flex-col gap-5" onSubmit={form.handleSubmit((values) => accept.mutate(values))}>
      <p className="text-body-sm">
        Hello {display_name}. <span className="font-semibold">{hospital}</span> invited you to sign in with the email below.
      </p>
      <InlineError
        title={accept.error && !isOutcomeUnknown(accept.error) ? "Your password was not set" : undefined}
        error={accept.error}
        unknownOutcome={{ title: "We couldn't confirm that your password was set", hint: "Try to sign in with it. If that fails, set it again here." }}
      />
      <FieldGroup>
        <Field>
          <FieldLabel htmlFor="email">Work email</FieldLabel>
          {/* Read only, so a password manager stores the password under the right address. */}
          <Input id="email" type="email" autoComplete="username" readOnly value={email} className="bg-muted" />
        </Field>
        <Field data-invalid={!!errors.password}>
          <FieldLabel htmlFor="password">New password</FieldLabel>
          <PasswordInput
            id="password"
            autoComplete="new-password"
            aria-invalid={!!errors.password}
            aria-describedby={errors.password ? "password-hint password-error" : "password-hint"}
            {...form.register("password")}
          />
          <FieldDescription id="password-hint">
            At least {STAFF_PASSWORD_MIN} characters. It is the same at every hospital where you use this email.
          </FieldDescription>
          <FieldError id="password-error" errors={[errors.password]} />
        </Field>
        <Field data-invalid={!!errors.confirmPassword}>
          <FieldLabel htmlFor="repeat">Repeat the password</FieldLabel>
          <PasswordInput
            id="repeat"
            autoComplete="new-password"
            aria-invalid={!!errors.confirmPassword}
            aria-describedby={errors.confirmPassword ? "repeat-error" : undefined}
            {...form.register("confirmPassword")}
          />
          <FieldError id="repeat-error" errors={[errors.confirmPassword]} />
        </Field>
      </FieldGroup>
      <Button type="submit" size="lg" disabled={busy}>
        {busy ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
        Set password
      </Button>
    </form>
  );
}
