"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, LoaderCircle, ShieldAlert, UserCheck } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState } from "@/components/states";
import { useToast } from "@/components/toaster";
import { formatUtcTimestamp } from "@/lib/dates";
import { decideProfileClaim, getProfileClaims, type ClaimReview } from "@/lib/api/profile-claims";
import { queryKeys } from "@/lib/query";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Field, FieldError, FieldLabel } from "@slotsense/ui/field";
import { Textarea } from "@slotsense/ui/textarea";

const REASON_MAX = 300; // RejectBody in clinic/patients/api/staff.py

const HELD_BECAUSE: Record<NonNullable<ClaimReview["hold_reason"]>, string> = {
  caregivers_not_told: "No message about this claim reached the family, so they could not object.",
  earlier_dispute: "The family objected to an earlier claim from this number.",
  contested: "Another number also claimed this profile with the same name and date of birth.",
};

/**
 * Profile claims for the front desk (E06-S06, D-92; frontend LLD /patients/profile-claims): a claim a caregiver
 * objected to waits here until the desk upholds or rejects it, and a claim refused after three wrong attempts waits
 * until the desk has followed it up.
 */
export function ProfileClaims() {
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  const cursor = cursors[cursors.length - 1];
  const page = useQuery({
    queryKey: queryKeys.profileClaims(cursor),
    queryFn: ({ signal }) => getProfileClaims(cursor, signal),
  });

  return (
    <>
      <PageHeader
        title="Profile claims to review"
        description="Someone asked to take over a profile with their own mobile number. Check an ID and talk to the family before you decide."
      />
      {page.isPending ? (
        <LoadingState label="Loading the claims to review" />
      ) : page.isError ? (
        <ErrorState what="the claims to review" error={page.error} onRetry={() => page.refetch()} />
      ) : page.data.items.length === 0 ? (
        <EmptyState icon={UserCheck} title="Nothing to review" description="Disputed, held and refused profile claims appear here." />
      ) : (
        <div className="space-y-4">
          <ul className="space-y-3">
            {page.data.items.map((item) => (
              <ClaimRow key={item.claim_id} item={item} etag={page.data.etags[item.claim_id]} />
            ))}
          </ul>
          <div className="flex flex-wrap gap-2">
            {cursors.length > 1 ? (
              <Button variant="outline" onClick={() => setCursors((all) => all.slice(0, -1))}>
                Previous
              </Button>
            ) : null}
            {page.data.next_cursor ? (
              <Button variant="outline" onClick={() => setCursors((all) => [...all, page.data.next_cursor])}>
                Next
              </Button>
            ) : null}
          </div>
        </div>
      )}
    </>
  );
}

function ClaimRow({ item, etag }: { item: ClaimReview; etag: string | undefined }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const id = useId();
  // A disputed or held claim is decided by Uphold or Reject; a refused one is only marked as reviewed.
  const disputed = item.kind !== "refused";
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [reasonProblem, setReasonProblem] = useState<string | null>(null);
  const decide = useMutation({
    mutationFn: (decision: { uphold: true } | { reason: string }) => decideProfileClaim(item.claim_id, etag ?? "", decision),
    onSuccess: ({ data }) => {
      const title = {
        completed: `The profile of ${data.person_name ?? "the patient"} moved to the claimant's number`,
        cancelled: "The claim was cancelled: the record changed during the wait",
        rejected: `The claim on ${data.person_name ?? "the patient"} was rejected`,
        refused: "Marked as reviewed",
        disputed: "Saved",
        held: "Saved",
      }[data.status];
      notify({ tone: "success", title });
      void queryClient.invalidateQueries({ queryKey: queryKeys.profileClaimsAll });
    },
    onError: (error) => {
      // Someone decided first, or the claim changed meanwhile: show the list as it is now.
      if (isApiError(error) && (error.status === 412 || error.status === 409)) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.profileClaimsAll });
      }
    },
  });
  const stale = isApiError(decide.error) && (decide.error.status === 412 || decide.error.status === 409);

  function reject() {
    const text = reason.trim();
    if (text === "") {
      setReasonProblem(disputed ? "Say why, so the front desk can tell the family." : "Note how you followed this up.");
      document.getElementById(`${id}-reason`)?.focus();
      return;
    }
    setReasonProblem(null);
    decide.mutate({ reason: text });
  }

  return (
    <li aria-labelledby={`${id}-name`} className="space-y-4 rounded-xl border bg-card p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <h2 id={`${id}-name`} className="text-title font-medium">
            {item.person_id ? (
              <Link href={`/patients/${encodeURIComponent(item.person_id)}`} className="underline-offset-4 hover:underline">
                {item.person_name || "Unnamed patient"}
              </Link>
            ) : (
              "No profile matched"
            )}
          </h2>
          <p className="text-body-sm text-muted-foreground">
            Asked {formatUtcTimestamp(item.created_at)}
            {item.claimant_last4 ? ` from the mobile number ending ${item.claimant_last4}` : ""}
          </p>
        </div>
        <p className="flex items-center gap-1.5 text-body-sm font-medium">
          <ShieldAlert aria-hidden className="size-4" />
          {item.kind === "dispute" ? "The family objected" : item.kind === "held" ? "Needs a check" : "Refused after 3 wrong attempts"}
        </p>
      </div>
      <p className="text-body-sm">
        {item.kind === "dispute"
          ? `The family on the number ending ${item.disputed_by_last4 ?? "(not recorded)"} objected${
              item.disputed_at ? ` ${formatUtcTimestamp(item.disputed_at)}` : ""
            }. Uphold moves the profile to the claimant's number now; Reject keeps it with the family.`
          : item.kind === "held"
            ? `${item.hold_reason ? HELD_BECAUSE[item.hold_reason] : "This claim needs a check."}${
                item.disputed_at
                  ? ` The family on the number ending ${item.disputed_by_last4 ?? "(not recorded)"} objected ${formatUtcTimestamp(item.disputed_at)}.`
                  : ""
              } Talk to the family and check an ID: Uphold moves the profile to the claimant's number now; Reject keeps it with the family.`
            : "The name or date of birth did not match three times. Call the number or wait for the person to come in with an ID, then note what you did."}
      </p>
      {rejecting ? (
        <Field data-invalid={reasonProblem ? true : undefined}>
          <FieldLabel htmlFor={`${id}-reason`}>{disputed ? "Reason for rejecting" : "What you did"}</FieldLabel>
          <Textarea
            id={`${id}-reason`}
            value={reason}
            maxLength={REASON_MAX}
            onChange={(event) => setReason(event.target.value)}
            aria-invalid={reasonProblem ? true : undefined}
            aria-describedby={reasonProblem ? `${id}-reason-problem` : undefined}
            rows={2}
          />
          {reasonProblem ? <FieldError id={`${id}-reason-problem`}>{reasonProblem}</FieldError> : null}
        </Field>
      ) : null}
      {decide.isError ? (
        stale ? (
          <p role="alert" className="font-medium">
            Someone else decided this, or the claim changed meanwhile. The list now shows the latest.
          </p>
        ) : (
          <InlineError error={decide.error} />
        )
      ) : null}
      <div className="flex flex-wrap gap-2">
        {rejecting ? (
          <>
            <Button variant={disputed ? "destructive" : "default"} onClick={reject} disabled={decide.isPending} aria-busy={decide.isPending}>
              {decide.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
              {disputed ? "Reject the claim" : "Mark as reviewed"}
            </Button>
            <Button variant="outline" onClick={() => setRejecting(false)} disabled={decide.isPending}>
              Back
            </Button>
          </>
        ) : (
          <>
            {disputed ? (
              <Button onClick={() => decide.mutate({ uphold: true })} disabled={decide.isPending || !etag} aria-busy={decide.isPending}>
                {decide.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <CircleCheck aria-hidden />}
                Uphold the claim
              </Button>
            ) : null}
            <Button variant="outline" onClick={() => setRejecting(true)} disabled={decide.isPending || !etag}>
              {disputed ? "Reject" : "Mark as reviewed"}
            </Button>
          </>
        )}
      </div>
    </li>
  );
}
