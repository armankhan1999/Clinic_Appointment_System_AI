"use client";

import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleDashed, CircleX, CreditCard, LoaderCircle, Undo2 } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import { newIdempotencyKey } from "@/lib/api/family";
import { cancelIntent, getIntents, resendLink, rupees, type IntentFilter, type PaymentIntent } from "@/lib/api/payments";
import { can } from "@/lib/permissions";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { Button } from "@slotsense/ui/button";
import { Tabs, TabsList, TabsTrigger } from "@slotsense/ui/tabs";

import { RefundDialog } from "./refund-dialog";
import { useWhen } from "./when";

const FILTERS: { value: IntentFilter; label: string }[] = [
  { value: "open", label: "Waiting" },
  { value: "paid", label: "Paid" },
  { value: "closed", label: "Ended" },
  { value: "all", label: "All" },
];

// Text and icon for every status; "Paid" only ever from the gateway-confirmed record (LLD 12.8).
const STATUS: Record<string, { label: string; tone: "booked" | "completed" | "cancelled" | "attention" | "neutral"; icon: typeof CircleCheck }> = {
  created: { label: "Making link", tone: "neutral", icon: CircleDashed },
  link_sent: { label: "Waiting for payment", tone: "attention", icon: CircleDashed },
  paid: { label: "Paid", tone: "completed", icon: CircleCheck },
  partially_refunded: { label: "Partly refunded", tone: "booked", icon: Undo2 },
  refunded: { label: "Refunded", tone: "booked", icon: Undo2 },
  expired: { label: "Expired", tone: "cancelled", icon: CircleX },
  cancelled: { label: "Cancelled", tone: "cancelled", icon: CircleX },
  failed: { label: "Failed", tone: "cancelled", icon: CircleX },
};

const CHANNEL: Record<string, string> = { payment_link: "Payment link", whatsapp_card: "WhatsApp", counter_qr: "Counter QR", web: "Patient app" };

export function PaymentsPage() {
  const [filter, setFilter] = useState<IntentFilter>("open");
  const intents = useInfiniteQuery({
    queryKey: queryKeys.intents(filter),
    queryFn: ({ pageParam, signal }) => getIntents(filter, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
  const items = intents.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <>
      <PageHeader title="Payments" description="Payment requests for appointments, as the gateway confirmed them." />
      <div className="space-y-4">
        <Tabs value={filter} onValueChange={(value) => setFilter(value as IntentFilter)}>
          <TabsList aria-label="Show payment requests">
            {FILTERS.map((each) => (
              <TabsTrigger key={each.value} value={each.value}>
                {each.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
        <RefetchNotice query={intents} what="payment requests" />
        {intents.isPending ? (
          <LoadingState label="Loading payment requests" rows={4} />
        ) : intents.isLoadingError ? (
          <ErrorState what="payment requests" error={intents.error} onRetry={() => void intents.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState icon={CreditCard} title="No payment requests here" description="Requests appear when a booking needs payment or the desk sends a link." />
        ) : (
          <ul className="space-y-3" aria-label="Payment requests">
            {items.map((intent) => (
              <IntentRow key={intent.id} intent={intent} />
            ))}
          </ul>
        )}
        {intents.hasNextPage ? (
          <Button variant="outline" disabled={intents.isFetchingNextPage} onClick={() => void intents.fetchNextPage()}>
            {intents.isFetchingNextPage ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
            Show more
          </Button>
        ) : null}
      </div>
    </>
  );
}

function IntentRow({ intent }: { intent: PaymentIntent }) {
  const when = useWhen();
  const session = useSession();
  const notify = useToast();
  const queryClient = useQueryClient();
  const [resendKey, setResendKey] = useState(newIdempotencyKey);
  const [confirming, setConfirming] = useState(false);
  const refresh = () => queryClient.invalidateQueries({ queryKey: queryKeys.intentsAll });
  const resend = useMutation({
    mutationFn: () => resendLink(intent.id, resendKey),
    onSuccess: () => {
      setResendKey(newIdempotencyKey());
      notify({ tone: "success", title: "Payment link sent again", description: "The patient gets it on their usual channel." });
    },
    onSettled: refresh,
  });
  const cancel = useMutation({
    mutationFn: () => cancelIntent(intent.id),
    onSuccess: (data) => {
      setConfirming(false);
      notify(
        data.link_cancel_pending
          ? { tone: "success", title: "Request cancelled", description: "The gateway has not confirmed the link is closed yet; we keep asking." }
          : { tone: "success", title: "Request cancelled", description: "The link can no longer be paid." },
      );
    },
    onSettled: refresh,
  });
  const status = STATUS[intent.status] ?? { label: intent.status, tone: "neutral" as const, icon: CircleDashed };
  const open = intent.status === "created" || intent.status === "link_sent";
  const collect = can(session.data, "payments.collect");
  const refundable = (intent.status === "paid" || intent.status === "partially_refunded") && can(session.data, "refunds.request");
  const [refunding, setRefunding] = useState(false);

  return (
    <li className="space-y-3 rounded-xl border bg-card p-4">
      <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
        <div className="space-y-1">
          <p className="font-medium">
            {rupees(intent.amount_paise)}
            {intent.appointment_ref ? <span className="text-muted-foreground"> · Appointment {intent.appointment_ref}</span> : null}
          </p>
          <p className="flex flex-wrap items-center gap-2 text-body-sm">
            <Pill tone={status.tone} icon={status.icon}>
              {status.label}
            </Pill>
            <span>{CHANNEL[intent.channel] ?? intent.channel}</span>
            <span className="text-muted-foreground">{open ? `Ends ${when(intent.expires_at)}` : `Made ${when(intent.created_at)}`}</span>
          </p>
          {intent.link_cancel_pending ? <p className="text-body-sm text-status-attention">Closing the link at the gateway…</p> : null}
        </div>
        {refundable ? (
          <Button variant="outline" onClick={() => setRefunding(true)}>
            <Undo2 aria-hidden /> Refund
          </Button>
        ) : null}
        {open && collect ? (
          <div className="flex flex-wrap gap-2">
            {intent.channel !== "counter_qr" ? (
              <Button variant="outline" disabled={resend.isPending} onClick={() => resend.mutate()}>
                {resend.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
                Send link again
              </Button>
            ) : null}
            <Button variant="outline" onClick={() => setConfirming(true)}>
              Cancel request
            </Button>
          </div>
        ) : null}
      </div>
      <InlineError title="The link was not sent" error={resend.error} />
      {refundable ? <RefundDialog intentId={intent.id} open={refunding} onOpenChange={setRefunding} /> : null}
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title="Cancel this payment request?"
        description="The patient can no longer pay this link. A booking waiting for this payment is released."
        confirmLabel="Cancel request"
        destructive
        pending={cancel.isPending}
        error={cancel.error}
        onConfirm={() => cancel.mutate()}
      />
    </li>
  );
}
