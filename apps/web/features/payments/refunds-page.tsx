"use client";

import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleDashed, CircleX, LoaderCircle, Undo2 } from "lucide-react";
import { useId, useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState, RefetchNotice } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import { StepUpNotice, needsFreshSignIn } from "@/features/staff/step-up";
import { approveRefund, getRefunds, rejectRefund, rupees, type RefundFilter, type RefundRequest } from "@/lib/api/payments";
import { can } from "@/lib/permissions";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { Button } from "@slotsense/ui/button";
import { Label } from "@slotsense/ui/label";
import { Tabs, TabsList, TabsTrigger } from "@slotsense/ui/tabs";

import { REFUND_REASONS } from "./refund-dialog";
import { useWhen } from "./when";

const FILTERS: { value: RefundFilter; label: string }[] = [
  { value: "pending_approval", label: "Pending approval" },
  { value: "open", label: "In progress" },
  { value: "done", label: "Done" },
  { value: "all", label: "All" },
];

// Statuses as text and icon (LLD 12.8): "Pending approval", "Pending" and "Processed".
const STATUS: Record<string, { label: string; tone: "completed" | "cancelled" | "attention" | "neutral"; icon: typeof CircleCheck }> = {
  requested: { label: "Pending approval", tone: "attention", icon: CircleDashed },
  approved: { label: "Pending", tone: "neutral", icon: CircleDashed },
  processing: { label: "Pending", tone: "neutral", icon: CircleDashed },
  processed: { label: "Processed", tone: "completed", icon: CircleCheck },
  failed: { label: "Failed", tone: "cancelled", icon: CircleX },
  rejected: { label: "Rejected", tone: "cancelled", icon: CircleX },
};

const REJECT_REASONS: { code: string; label: string }[] = [
  { code: "not_eligible", label: "Not eligible under our refund rule" },
  { code: "duplicate_request", label: "Already refunded or requested" },
  { code: "other", label: "Another reason" },
];

const reasonLabel = (code: string) => REFUND_REASONS.find((each) => each.code === code)?.label ?? code;

export function RefundsPage() {
  const session = useSession();
  const approver = can(session.data, "refunds.approve");
  const [filter, setFilter] = useState<RefundFilter>(approver ? "pending_approval" : "open");
  const refunds = useInfiniteQuery({
    queryKey: queryKeys.refunds(filter),
    queryFn: ({ pageParam, signal }) => getRefunds(filter, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    enabled: can(session.data, "refunds.read"),
  });
  const items = refunds.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <>
      <PageHeader
        title="Refunds"
        description="Refunds go back to the patient's original payment. Start one from a paid request on the Payments page."
      />
      {!can(session.data, "refunds.read") ? (
        <p className="text-body-sm">You can request refunds from the Payments page; finance sees the list here.</p>
      ) : (
        <div className="space-y-4">
          <Tabs value={filter} onValueChange={(value) => setFilter(value as RefundFilter)}>
            <TabsList aria-label="Show refunds">
              {FILTERS.map((each) => (
                <TabsTrigger key={each.value} value={each.value}>
                  {each.label}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
          <RefetchNotice query={refunds} what="refunds" />
          {refunds.isPending ? (
            <LoadingState label="Loading refunds" rows={3} />
          ) : refunds.isLoadingError ? (
            <ErrorState what="refunds" error={refunds.error} onRetry={() => void refunds.refetch()} />
          ) : items.length === 0 ? (
            <EmptyState icon={Undo2} title="No refunds here" description="Refund requests appear here as soon as they are made." />
          ) : (
            <ul className="space-y-3" aria-label="Refunds">
              {items.map((refund) => (
                <RefundRow key={refund.id} refund={refund} approver={approver} />
              ))}
            </ul>
          )}
          {refunds.hasNextPage ? (
            <Button variant="outline" disabled={refunds.isFetchingNextPage} onClick={() => void refunds.fetchNextPage()}>
              {refunds.isFetchingNextPage ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
              Show more
            </Button>
          ) : null}
        </div>
      )}
    </>
  );
}

function RefundRow({ refund, approver }: { refund: RefundRequest; approver: boolean }) {
  const ids = useId();
  const when = useWhen();
  const notify = useToast();
  const queryClient = useQueryClient();
  const [dialog, setDialog] = useState<"approve" | "reject" | null>(null);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);
  const settle = () => queryClient.invalidateQueries({ queryKey: queryKeys.refundsAll });
  const approve = useMutation({
    mutationFn: () => approveRefund(refund),
    onSuccess: () => {
      setDialog(null);
      notify({ tone: "success", title: "Refund approved", description: "The gateway sends the money back to the original payment." });
    },
    onSettled: settle,
  });
  const reject = useMutation({
    mutationFn: () => rejectRefund(refund, reason),
    onSuccess: () => {
      setDialog(null);
      notify({ tone: "success", title: "Refund rejected", description: "The requester sees your reason." });
    },
    onSettled: settle,
  });
  const status = STATUS[refund.status] ?? { label: refund.status, tone: "neutral" as const, icon: CircleDashed };
  const decidable = approver && refund.status === "requested" && refund.needs_approval;
  const stepUp = needsFreshSignIn(approve.error) || needsFreshSignIn(reject.error);

  return (
    <li className="space-y-3 rounded-xl border bg-card p-4">
      <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
        <div className="space-y-1">
          <p className="font-medium">
            {rupees(refund.amount_paise)} <span className="text-muted-foreground">· {reasonLabel(refund.reason_code)}</span>
          </p>
          <p className="flex flex-wrap items-center gap-2 text-body-sm">
            <Pill tone={status.tone} icon={status.icon}>
              {status.label}
            </Pill>
            <span className="text-muted-foreground">
              Asked {when(refund.created_at)}
              {refund.requested_by_you ? " by you" : ""}
              {refund.processed_at ? ` · processed ${when(refund.processed_at)}` : ""}
            </span>
          </p>
        </div>
        {decidable ? (
          refund.requested_by_you ? (
            <p className="text-body-sm text-muted-foreground">Another approver decides refunds you asked for.</p>
          ) : (
            <div className="flex flex-wrap gap-2">
              <Button onClick={() => setDialog("approve")}>Approve</Button>
              <Button variant="outline" onClick={() => setDialog("reject")}>
                Reject
              </Button>
            </div>
          )
        ) : null}
      </div>
      {stepUp ? <StepUpNotice /> : null}
      <ConfirmDialog
        open={dialog === "approve"}
        onOpenChange={(open) => setDialog(open ? "approve" : null)}
        title={`Approve the ${rupees(refund.amount_paise)} refund?`}
        description="The gateway refunds this amount to the patient's original payment. It cannot be undone."
        confirmLabel="Approve refund"
        pending={approve.isPending}
        error={needsFreshSignIn(approve.error) ? null : approve.error}
        onConfirm={() => approve.mutate()}
      />
      <ConfirmDialog
        open={dialog === "reject"}
        onOpenChange={(open) => setDialog(open ? "reject" : null)}
        title="Reject this refund?"
        description="No money goes back. Say why, so the requester can tell the patient."
        confirmLabel="Reject refund"
        destructive
        pending={reject.isPending}
        error={needsFreshSignIn(reject.error) ? null : reject.error}
        onConfirm={() => {
          if (reason === "") {
            setReasonError("Choose a reason.");
            return;
          }
          setReasonError(null);
          reject.mutate();
        }}
      >
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-reject`}>Reason</Label>
          <select
            id={`${ids}-reject`}
            className="h-11 w-full rounded-md border bg-background px-3 text-body-sm"
            value={reason}
            aria-invalid={reasonError !== null}
            onChange={(e) => setReason(e.target.value)}
          >
            <option value="">Choose a reason</option>
            {REJECT_REASONS.map((each) => (
              <option key={each.code} value={each.code}>
                {each.label}
              </option>
            ))}
          </select>
          {reasonError ? (
            <p role="alert" className="text-body-sm text-destructive">
              {reasonError}
            </p>
          ) : null}
        </div>
      </ConfirmDialog>
    </li>
  );
}
