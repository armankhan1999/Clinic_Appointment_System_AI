"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarCheck2, CircleCheck, Clock, LoaderCircle } from "lucide-react";
import Link from "next/link";
import { useId, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState } from "@/components/states";
import { useToast } from "@/components/toaster";
import { decideChangeRequest, getChangeRequests, type ChangeRequest } from "@/lib/api/family";
import { formatLongDate, formatUtcTimestamp } from "@/lib/dates";
import { queryKeys } from "@/lib/query";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Field, FieldError, FieldLabel } from "@slotsense/ui/field";
import { Textarea } from "@slotsense/ui/textarea";

const REASON_MAX = 300; // RejectBody in clinic/patients/api/staff.py

/**
 * Dates of birth that caregivers asked to change after the holder's code, for the front desk to check against an ID
 * (E06-S08-AC3; frontend LLD /patients/change-requests). The stored date changes only on Approve.
 */
export function ChangeRequests() {
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  const cursor = cursors[cursors.length - 1];
  const page = useQuery({
    queryKey: queryKeys.changeRequests(cursor),
    queryFn: ({ signal }) => getChangeRequests(cursor, signal),
  });

  return (
    <>
      <PageHeader
        title="Date-of-birth changes to check"
        description="Caregivers asked for these after a code to the family's mobile number. Check an ID before you approve."
      />
      {page.isPending ? (
        <LoadingState label="Loading the changes to check" />
      ) : page.isError ? (
        <ErrorState what="the changes to check" error={page.error} onRetry={() => page.refetch()} />
      ) : page.data.items.length === 0 ? (
        <EmptyState icon={CalendarCheck2} title="Nothing to check" description="New date-of-birth changes appear here." />
      ) : (
        <div className="space-y-4">
          <ul className="space-y-3">
            {page.data.items.map((item) => (
              <ChangeRow key={item.change_request_id} item={item} etag={page.data.etags[item.change_request_id]} />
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

function ChangeRow({ item, etag }: { item: ChangeRequest; etag: string | undefined }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const id = useId();
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [reasonProblem, setReasonProblem] = useState<string | null>(null);
  const decide = useMutation({
    mutationFn: (decision: { approve: true } | { reason: string }) => decideChangeRequest(item.change_request_id, etag ?? "", decision),
    onSuccess: ({ data }) => {
      notify({
        tone: "success",
        title: data.status === "approved" ? `Date of birth of ${data.person_name} changed` : `Change for ${data.person_name} rejected`,
      });
      void queryClient.invalidateQueries({ queryKey: queryKeys.changeRequestsAll });
    },
    onError: (error) => {
      // Someone decided first, or the record changed meanwhile: show the list as it is now.
      if (isApiError(error) && (error.status === 412 || error.status === 409)) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.changeRequestsAll });
      }
    },
  });
  const stale = isApiError(decide.error) && (decide.error.status === 412 || decide.error.status === 409);

  function reject() {
    const text = reason.trim();
    if (text === "") {
      setReasonProblem("Say why, so the front desk can tell the family.");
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
            <Link href={`/patients/${encodeURIComponent(item.person_id)}`} className="underline-offset-4 hover:underline">
              {item.person_name || "Unnamed patient"}
            </Link>
          </h2>
          <p className="text-body-sm text-muted-foreground">
            Asked {formatUtcTimestamp(item.requested_at)}
            {item.holder_phone_last4 ? ` from the mobile number ending ${item.holder_phone_last4}` : ""}
          </p>
        </div>
        <p className="flex items-center gap-1.5 text-body-sm font-medium">
          <Clock aria-hidden className="size-4" />
          Waiting for a decision
        </p>
      </div>
      <dl className="grid gap-3 sm:grid-cols-2">
        <div className="rounded-lg border p-3">
          <dt className="text-body-sm text-muted-foreground">Date of birth now</dt>
          <dd className="font-medium tabular-nums">{item.current_value ? formatLongDate(item.current_value) : "Not recorded"}</dd>
        </div>
        <div className="rounded-lg border p-3">
          <dt className="text-body-sm text-muted-foreground">Date of birth asked for</dt>
          <dd className="font-medium tabular-nums">{formatLongDate(item.requested_value)}</dd>
        </div>
      </dl>
      {rejecting ? (
        <Field data-invalid={reasonProblem ? true : undefined}>
          <FieldLabel htmlFor={`${id}-reason`}>Reason for rejecting</FieldLabel>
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
            Someone else decided this, or the record changed meanwhile. The list now shows the latest.
          </p>
        ) : (
          <InlineError error={decide.error} />
        )
      ) : null}
      <div className="flex flex-wrap gap-2">
        {rejecting ? (
          <>
            <Button variant="destructive" onClick={reject} disabled={decide.isPending} aria-busy={decide.isPending}>
              {decide.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
              Reject the change
            </Button>
            <Button variant="outline" onClick={() => setRejecting(false)} disabled={decide.isPending}>
              Back
            </Button>
          </>
        ) : (
          <>
            <Button onClick={() => decide.mutate({ approve: true })} disabled={decide.isPending || !etag} aria-busy={decide.isPending}>
              {decide.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <CircleCheck aria-hidden />}
              Approve
            </Button>
            <Button variant="outline" onClick={() => setRejecting(true)} disabled={decide.isPending}>
              Reject
            </Button>
          </>
        )}
      </div>
    </li>
  );
}
