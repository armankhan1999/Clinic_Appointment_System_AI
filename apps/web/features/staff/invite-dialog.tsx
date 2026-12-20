"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Send } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { InlineError } from "@/components/states";
import { useToast } from "@/components/toaster";
import { inviteAgain, inviteStaff, type RoleOption, type StaffMember } from "@/lib/api/identity";
import type { Session } from "@/lib/api/schemas";
import { queryKeys } from "@/lib/query";
import { inviteSchema, workEmailSchema, type InviteForm, type WorkEmailForm } from "@/lib/validation/forms";
import { applyApiFieldErrors } from "@slotsense/api-client/field-errors";
import { Button } from "@slotsense/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@slotsense/ui/dialog";
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";

import { RoleEditor, assignmentsOf, newLine, problemWith } from "./role-editor";

const UNSURE = {
  title: "We couldn't confirm that the invitation went out",
  hint: "Look for the person in the list. If they are there, send the invitation again from their menu.",
};

/** A new colleague: who they are, what they do, where. They choose their own password from the email. */
export function InviteDialog({ session, roles, onClose }: { session: Session; roles: RoleOption[]; onClose: () => void }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [lines, setLines] = useState(() => [newLine(session, roles)]);
  const [problem, setProblem] = useState<string | null>(null);
  const form = useForm<InviteForm>({ resolver: zodResolver(inviteSchema), defaultValues: { display_name: "", email: "" } });
  const { errors } = form.formState;

  const invite = useMutation({
    mutationFn: (values: InviteForm) => inviteStaff({ ...values, roles: assignmentsOf(lines) }),
    onSuccess: (_, values) => {
      notify({ tone: "success", title: "Invitation sent", description: `${values.display_name} has 7 days to accept it.` });
      onClose();
    },
    onError: (error) => applyApiFieldErrors(error, form.setError, { email: "email", display_name: "display_name" }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.staff }),
  });

  return (
    <Dialog open onOpenChange={(open) => (!open && !invite.isPending ? onClose() : undefined)}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Invite a colleague</DialogTitle>
          <DialogDescription>They get an email with a link and choose their own password.</DialogDescription>
        </DialogHeader>
        <form
          noValidate
          className="flex flex-col gap-5"
          onSubmit={(event) => {
            const found = lines.length === 0 ? "Give at least one role." : problemWith(lines);
            setProblem(found);
            void form.handleSubmit((values) => (found ? undefined : invite.mutate(values)))(event);
          }}
        >
          <FieldGroup>
            <Field data-invalid={!!errors.display_name}>
              <FieldLabel htmlFor="invite-name">Name</FieldLabel>
              <Input
                id="invite-name"
                autoComplete="off"
                aria-invalid={!!errors.display_name}
                aria-describedby={errors.display_name ? "invite-name-error" : undefined}
                {...form.register("display_name")}
              />
              <FieldError id="invite-name-error" errors={[errors.display_name]} />
            </Field>
            <Field data-invalid={!!errors.email}>
              <FieldLabel htmlFor="invite-email">Work email</FieldLabel>
              <Input
                id="invite-email"
                type="email"
                autoComplete="off"
                aria-invalid={!!errors.email}
                aria-describedby={errors.email ? "invite-email-hint invite-email-error" : "invite-email-hint"}
                {...form.register("email")}
              />
              <FieldDescription id="invite-email-hint">Their own mailbox: every sign-in sends a code to it.</FieldDescription>
              <FieldError id="invite-email-error" errors={[errors.email]} />
            </Field>
          </FieldGroup>
          <RoleEditor
            session={session}
            roles={roles}
            lines={lines}
            problem={problem}
            onChange={(next) => {
              setLines(next);
              setProblem(null);
            }}
          />
          <InlineError title="The invitation was not sent" error={invite.error} unknownOutcome={UNSURE} />
          <DialogFooter>
            <Button type="button" variant="outline" disabled={invite.isPending} onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={invite.isPending}>
              {invite.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Send aria-hidden />}
              Send invitation
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** An account that exists already: one that has no email yet, or whose first invitation got lost. */
export function InviteAgainDialog({ member, onClose }: { member: StaffMember; onClose: () => void }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const form = useForm<WorkEmailForm>({ resolver: zodResolver(workEmailSchema), defaultValues: { email: member.email ?? "" } });
  const { errors } = form.formState;
  const invite = useMutation({
    mutationFn: ({ email }: WorkEmailForm) => inviteAgain(member.id, email),
    onSuccess: () => {
      notify({ tone: "success", title: "Invitation sent", description: `${member.display_name} has 7 days to accept it.` });
      onClose();
    },
    onError: (error) => applyApiFieldErrors(error, form.setError, { email: "email" }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.staff }),
  });
  return (
    <Dialog open onOpenChange={(open) => (!open && !invite.isPending ? onClose() : undefined)}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Invite {member.display_name} by email</DialogTitle>
          <DialogDescription>A link that was sent before stops working.</DialogDescription>
        </DialogHeader>
        <form noValidate className="flex flex-col gap-5" onSubmit={form.handleSubmit((values) => invite.mutate(values))}>
          <Field data-invalid={!!errors.email}>
            <FieldLabel htmlFor="again-email">Work email</FieldLabel>
            <Input
              id="again-email"
              type="email"
              autoComplete="off"
              aria-invalid={!!errors.email}
              aria-describedby={errors.email ? "again-email-error" : undefined}
              {...form.register("email")}
            />
            <FieldError id="again-email-error" errors={[errors.email]} />
          </Field>
          <InlineError title="The invitation was not sent" error={invite.error} unknownOutcome={UNSURE} />
          <DialogFooter>
            <Button type="button" variant="outline" disabled={invite.isPending} onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={invite.isPending}>
              {invite.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Send aria-hidden />}
              Send invitation
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
