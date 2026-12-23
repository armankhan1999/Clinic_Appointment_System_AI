"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import { useState, type FormEvent } from "react";

import { InlineError } from "@/components/states";
import { useToast } from "@/components/toaster";
import { getMoveTargets, moveTicket } from "@/lib/api/endpoints";
import type { Ticket } from "@/lib/api/schemas";
import { queryKeys } from "@/lib/query";
import { isApiError, isOutcomeUnknown } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@slotsense/ui/dialog";
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from "@slotsense/ui/field";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@slotsense/ui/select";
import { Skeleton } from "@slotsense/ui/skeleton";
import { Textarea } from "@slotsense/ui/textarea";

const REASON_MIN = 3;
const REASON_MAX = 500;

/** E01-S06-AC4: send a ticket to another branch's queue with a reason; only branches of its record group. */
export function MoveTicketDialog({ ticket, onClose }: { ticket: Ticket | null; onClose: () => void }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [branchId, setBranchId] = useState("");
  const [reason, setReason] = useState("");
  const [touched, setTouched] = useState(false);

  const targets = useQuery({
    queryKey: queryKeys.moveTargets(ticket?.id ?? ""),
    queryFn: ({ signal }) => getMoveTargets(ticket?.id ?? "", signal),
    enabled: ticket !== null,
  });

  const move = useMutation({
    mutationFn: (input: { id: string; branchId: string; reason: string }) =>
      moveTicket(input.id, input.branchId, input.reason),
    onSuccess: async () => {
      const name = targets.data?.items.find((each) => each.id === branchId)?.name ?? "the other branch";
      notify({ tone: "success", title: `Request moved to ${name}`, description: "It has left this list." });
      await queryClient.invalidateQueries({ queryKey: queryKeys.attention });
      close();
    },
    onError: (error) => {
      if (isOutcomeUnknown(error) || (isApiError(error) && ["CONFLICT", "NOT_FOUND"].includes(error.code))) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.attention });
      }
    },
  });

  function close() {
    setBranchId("");
    setReason("");
    setTouched(false);
    move.reset();
    onClose();
  }

  const reasonError =
    reason.trim().length < REASON_MIN ? `Say why in at least ${REASON_MIN} characters.` : undefined;
  const branchError = branchId ? undefined : "Choose the branch that should handle it.";

  function submit(event: FormEvent) {
    event.preventDefault();
    setTouched(true);
    if (!ticket || reasonError || branchError) return;
    move.mutate({ id: ticket.id, branchId, reason: reason.trim() });
  }

  const choices = targets.data?.items ?? [];

  return (
    <Dialog
      open={ticket !== null}
      onOpenChange={(open) => {
        if (!open && !move.isPending) close();
      }}
    >
      <DialogContent>
        <form noValidate onSubmit={submit} className="space-y-5">
          <DialogHeader>
            <DialogTitle>Move this request to another branch</DialogTitle>
            <DialogDescription>
              The branch you choose sees it in its list at once and it leaves yours. The chat moves with it.
            </DialogDescription>
          </DialogHeader>

          {targets.isPending ? (
            <div role="status" aria-live="polite">
              <span className="sr-only">Loading branches</span>
              <Skeleton className="h-10 w-full" />
            </div>
          ) : targets.isError ? (
            <InlineError error={targets.error} title="We couldn't load the branches" />
          ) : choices.length === 0 ? (
            <p role="status" className="text-muted-foreground">
              There is no other branch this request can go to. Patient records are kept separate between this
              branch&apos;s legal entity and the others.
            </p>
          ) : (
            <FieldGroup>
              <Field data-invalid={touched && !!branchError}>
                <FieldLabel htmlFor="move-branch">Branch</FieldLabel>
                <Select value={branchId} onValueChange={setBranchId}>
                  <SelectTrigger id="move-branch" className="w-full" aria-invalid={touched && !!branchError}>
                    <SelectValue placeholder="Choose a branch" />
                  </SelectTrigger>
                  <SelectContent>
                    {choices.map((branch) => (
                      <SelectItem key={branch.id} value={branch.id}>
                        {branch.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {touched && branchError ? <FieldError>{branchError}</FieldError> : null}
              </Field>
              <Field data-invalid={touched && !!reasonError}>
                <FieldLabel htmlFor="move-reason">Reason</FieldLabel>
                <Textarea
                  id="move-reason"
                  rows={3}
                  maxLength={REASON_MAX}
                  value={reason}
                  aria-invalid={touched && !!reasonError}
                  onChange={(event) => setReason(event.target.value)}
                  placeholder="For example: The patient wants physiotherapy at Koramangala"
                />
                <FieldDescription>Kept in the audit log only as a fingerprint; don&apos;t include health details.</FieldDescription>
                {touched && reasonError ? <FieldError>{reasonError}</FieldError> : null}
              </Field>
            </FieldGroup>
          )}

          <InlineError
            error={move.error}
            unknownOutcome={{
              title: "We couldn't confirm whether the request moved",
              hint: "Check the attention list before trying again. It is refreshing now.",
            }}
          />

          <DialogFooter>
            <Button type="button" variant="outline" disabled={move.isPending} onClick={close}>
              Keep it here
            </Button>
            <Button type="submit" disabled={move.isPending || choices.length === 0}>
              {move.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
              Move request
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
