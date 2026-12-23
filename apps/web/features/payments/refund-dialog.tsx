"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { ErrorState, InlineError, LoadingState } from "@/components/states";
import { useToast } from "@/components/toaster";
import { StepUpNotice, needsFreshSignIn } from "@/features/staff/step-up";
import { newIdempotencyKey } from "@/lib/api/family";
import { getIntent, getRefundQuote, requestRefund, rupees } from "@/lib/api/payments";
import { queryKeys } from "@/lib/query";
import { Button } from "@slotsense/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@slotsense/ui/dialog";
import { Label } from "@slotsense/ui/label";

export const REFUND_REASONS: { code: string; label: string }[] = [
  { code: "patient_cancelled", label: "The patient cancelled" },
  { code: "doctor_unavailable", label: "The doctor was not available" },
  { code: "duplicate_payment", label: "Paid twice" },
  { code: "wrong_amount", label: "Charged the wrong amount" },
  { code: "other", label: "Another reason" },
];

/** A refund always goes back to the original payment: there is no account or UPI field (E19-S07). */
export function RefundDialog({ intentId, open, onOpenChange }: { intentId: string; open: boolean; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Request a refund</DialogTitle>
          <DialogDescription>The money goes back to the payment the patient made. Your hospital&apos;s refund rule sets the amount.</DialogDescription>
        </DialogHeader>
        {open ? <RefundForm intentId={intentId} onDone={() => onOpenChange(false)} /> : null}
      </DialogContent>
    </Dialog>
  );
}

function RefundForm({ intentId, onDone }: { intentId: string; onDone: () => void }) {
  const ids = useId();
  const notify = useToast();
  const queryClient = useQueryClient();
  // One key per refund request: a double click or a retry makes one refund.
  const [key] = useState(newIdempotencyKey);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);
  const detail = useQuery({ queryKey: queryKeys.intent(intentId), queryFn: ({ signal }) => getIntent(intentId, signal) });
  const payment = detail.data?.payments.find((each) => each.status !== "failed" && each.refundable_paise > 0);
  const paymentId = payment?.id ?? "";
  const quote = useQuery({
    queryKey: ["refund-quote", paymentId],
    queryFn: ({ signal }) => getRefundQuote(paymentId, signal),
    enabled: paymentId !== "",
  });
  const ask = useMutation({
    mutationFn: () => requestRefund({ payment_id: paymentId, reason_code: reason, amount_paise: null }, key),
    onSuccess: (refund) => {
      notify(
        refund.needs_approval
          ? { tone: "success", title: "Refund sent for approval", description: "Finance approves it before the money goes back." }
          : { tone: "success", title: "Refund requested", description: "It goes back to the original payment." },
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.refundsAll });
      void queryClient.invalidateQueries({ queryKey: queryKeys.intentsAll });
      onDone();
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (reason === "") {
      setReasonError("Choose why the money goes back.");
      return;
    }
    setReasonError(null);
    ask.mutate();
  }

  if (detail.isPending) return <LoadingState label="Working out the refund" rows={2} />;
  if (detail.isError) return <ErrorState what="this payment" error={detail.error} onRetry={() => void detail.refetch()} />;
  if (!payment) return <p className="text-body-sm">Nothing on this request can be refunded.</p>;
  if (quote.isPending) return <LoadingState label="Working out the refund" rows={2} />;
  if (quote.isError) return <ErrorState what="the refund amount" error={quote.error} onRetry={() => void quote.refetch()} />;
  const q = quote.data;

  return (
    <form onSubmit={submit} className="space-y-4">
      <dl className="grid grid-cols-2 gap-2 text-body-sm">
        <dt className="text-muted-foreground">Paid</dt>
        <dd>{rupees(q.captured_paise)}</dd>
        {q.already_refunded_paise > 0 ? (
          <>
            <dt className="text-muted-foreground">Already refunded</dt>
            <dd>{rupees(q.already_refunded_paise)}</dd>
          </>
        ) : null}
        <dt className="text-muted-foreground">Refund by your rule</dt>
        <dd className="font-semibold">
          {rupees(q.allowed_paise)} ({q.percent}%{q.tier_min_hours !== null ? `, cancelled ${q.tier_min_hours}+ hours before` : ""})
        </dd>
      </dl>
      <div className="space-y-1.5">
        <Label htmlFor={`${ids}-reason`}>Reason</Label>
        <select
          id={`${ids}-reason`}
          className="h-11 w-full rounded-md border bg-background px-3 text-body-sm"
          value={reason}
          aria-invalid={reasonError !== null}
          aria-describedby={reasonError ? `${ids}-reason-error` : undefined}
          onChange={(e) => setReason(e.target.value)}
        >
          <option value="">Choose a reason</option>
          {REFUND_REASONS.map((each) => (
            <option key={each.code} value={each.code}>
              {each.label}
            </option>
          ))}
        </select>
        {reasonError ? (
          <p id={`${ids}-reason-error`} className="text-body-sm text-destructive">
            {reasonError}
          </p>
        ) : null}
      </div>
      {needsFreshSignIn(ask.error) ? <StepUpNotice /> : <InlineError title="The refund was not requested" error={ask.error} />}
      <DialogFooter>
        <Button type="submit" disabled={ask.isPending || q.allowed_paise === 0}>
          {ask.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
          Request {rupees(q.allowed_paise)} refund
        </Button>
      </DialogFooter>
    </form>
  );
}
