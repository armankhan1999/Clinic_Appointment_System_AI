"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleX, LoaderCircle, QrCode, Radio, RefreshCw, Send, Timer } from "lucide-react";
import { useEffect, useId, useMemo, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import { getDaySchedule } from "@/lib/api/endpoints";
import { newIdempotencyKey } from "@/lib/api/family";
import { cancelIntent, rupees, type PaymentIntent } from "@/lib/api/payments";
import type { Appointment } from "@/lib/api/schemas";
import { useClinicToday } from "@/lib/clinic-today";
import { queryKeys } from "@/lib/query";
import { Button } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { Label } from "@slotsense/ui/label";
import { cn } from "@slotsense/ui/utils";

import {
  HIS_RECEIPT_PATTERN,
  keepsKey,
  reasonOf,
  recordExternalPayment,
  sendPaymentLink,
  showCounterQr,
  useCounterIntent,
  type CounterQr,
  type ExternalPayment,
} from "./counter-api";

/*
 * The cashier counter (E19-S05-T04; frontend LLD 12.8). Paid is shown only from the intent the gateway
 * confirmed; there is no control to mark a gateway payment as paid. Cash or card taken on the HIS is recorded
 * with the HIS receipt number against the counter's open request.
 */

export function CounterPage() {
  const today = useClinicToday();
  const [search, setSearch] = useState("");
  const [chosen, setChosen] = useState<Appointment | null>(null);
  const ids = useId();
  const schedule = useQuery({
    queryKey: queryKeys.schedule(today),
    queryFn: ({ signal }) => getDaySchedule(today, signal),
  });
  const visits = useMemo(() => {
    const term = search.trim().toLowerCase();
    return (schedule.data?.doctors ?? [])
      .flatMap((doctor) => doctor.appointments)
      .filter((each) => each.status === "booked")
      .filter((each) => term === "" || each.patient.full_name.toLowerCase().includes(term) || each.reference.toLowerCase().includes(term))
      .sort((a, b) => a.start.localeCompare(b.start));
  }, [schedule.data, search]);

  return (
    <>
      <PageHeader title="Counter" description="Show a UPI QR for the exact fee. It turns Paid by itself once the gateway confirms the payment." />
      <div className="grid gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <section aria-labelledby={`${ids}-visits`} className="space-y-3">
          <h2 id={`${ids}-visits`} className="font-heading text-title-sm">
            Today&apos;s visits
          </h2>
          <div className="space-y-1.5">
            <Label htmlFor={`${ids}-search`}>Find a visit</Label>
            <Input
              id={`${ids}-search`}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Patient name or booking reference"
              maxLength={80}
            />
          </div>
          {schedule.isPending ? (
            <LoadingState label="Loading today's visits" rows={4} />
          ) : schedule.isLoadingError ? (
            <ErrorState what="today's visits" error={schedule.error} onRetry={() => void schedule.refetch()} />
          ) : visits.length === 0 ? (
            <EmptyState icon={QrCode} title="No visits to collect for" description={search ? "No booked visit matches this search." : "Booked visits of today appear here."} />
          ) : (
            <ul className="space-y-2" aria-label="Visits">
              {visits.map((visit) => {
                const selected = chosen?.id === visit.id;
                return (
                  <li key={visit.id}>
                    <button
                      type="button"
                      aria-pressed={selected}
                      onClick={() => setChosen(visit)}
                      className={cn(
                        "flex w-full flex-col items-start gap-0.5 rounded-xl border bg-card p-3 text-left outline-none transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring",
                        selected && "border-primary bg-muted",
                      )}
                    >
                      <span className="font-medium">{visit.patient.full_name}</span>
                      <span className="text-body-sm text-muted-foreground">
                        {visit.time_label} with {visit.doctor_name}
                        <span className="tabular"> · {visit.reference}</span>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
        <section aria-label="Collect the fee" className="min-w-0">
          {chosen ? (
            <CounterPanel key={chosen.id} visit={chosen} />
          ) : (
            <EmptyState icon={QrCode} title="Choose a visit" description="Pick the patient at the counter to show the QR for their fee." />
          )}
        </section>
      </div>
    </>
  );
}

function CounterPanel({ visit }: { visit: Appointment }) {
  const queryClient = useQueryClient();
  // One key per attempt: sent again after no answer, replaced after a refusal (the server ended that request).
  const [qrKey, setQrKey] = useState(newIdempotencyKey);
  const [linkKey] = useState(newIdempotencyKey);
  const [shown, setShown] = useState<CounterQr | null>(null);
  const { query, live } = useCounterIntent(shown?.intent.id ?? null);
  const intent: PaymentIntent | undefined = query.data?.intent ?? shown?.intent;

  const qr = useMutation({
    mutationFn: () => showCounterQr(visit.id, qrKey),
    onSuccess: (made) => {
      setShown(made);
      queryClient.setQueryData(queryKeys.intent(made.intent.id), undefined);
    },
    onError: (error) => {
      if (!keepsKey(error)) setQrKey(newIdempotencyKey());
    },
  });
  const link = useMutation({ mutationFn: () => sendPaymentLink(visit.id, linkKey) });
  const startOver = () => {
    setShown(null);
    setQrKey(newIdempotencyKey());
    qr.reset();
  };
  const cancel = useMutation({
    mutationFn: (id: string) => cancelIntent(id),
    onSuccess: startOver,
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.intentsAll }),
  });

  const noQr = reasonOf(qr.error) === "qr_not_supported";
  const status = intent?.status;

  return (
    <div className="space-y-4 rounded-xl border bg-card p-5">
      <div>
        <p className="font-heading text-title-sm">{visit.patient.full_name}</p>
        <p className="text-body-sm text-muted-foreground">
          {visit.time_label} with {visit.doctor_name} · <span className="tabular">{visit.reference}</span>
        </p>
      </div>

      {link.isSuccess ? (
        <p role="status" className="flex items-center gap-2 text-body-sm">
          <CircleCheck aria-hidden className="size-5 text-status-completed" />
          A payment link for {rupees(link.data.amount_paise)} was sent to the patient.
        </p>
      ) : noQr ? (
        <div className="space-y-3">
          <p className="text-body-sm">This hospital&apos;s gateway cannot show a QR for an exact amount. Send the patient a payment link instead.</p>
          <InlineError error={link.error} title="The link was not sent" unknownOutcome={{ title: "We couldn't confirm whether the link was sent", hint: "Send it again: the patient gets one link only." }} />
          <Button onClick={() => link.mutate()} disabled={link.isPending}>
            {link.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Send aria-hidden />}
            Send payment link
          </Button>
        </div>
      ) : shown === null ? (
        <div className="space-y-3">
          <InlineError
            error={qr.error}
            title="The QR was not shown"
            unknownOutcome={{ title: "We couldn't confirm whether the QR was made", hint: "Try again: the same request is sent, so no second QR is made." }}
          />
          <Button onClick={() => qr.mutate()} disabled={qr.isPending}>
            {qr.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : qr.isError ? <RefreshCw aria-hidden /> : <QrCode aria-hidden />}
            {qr.isError ? "Try again" : "Show QR"}
          </Button>
        </div>
      ) : status === "paid" ? (
        <div role="status" className="flex items-center gap-3 rounded-xl border border-status-completed-edge bg-status-completed-bg p-4">
          <CircleCheck aria-hidden className="size-8 shrink-0 text-status-completed" />
          <div>
            <p className="font-heading text-title-sm">Paid {intent ? rupees(intent.amount_paise) : ""}</p>
            <p className="text-body-sm">The gateway confirmed the payment. The receipt is prepared for the patient.</p>
          </div>
        </div>
      ) : status !== undefined && status !== "created" && status !== "link_sent" ? (
        <div className="space-y-3">
          <p role="status" className="flex items-center gap-2 text-body-sm">
            <CircleX aria-hidden className="size-5 text-destructive" />
            {status === "expired" ? "The QR closed before a payment arrived." : "This payment request ended without a payment."}
          </p>
          <Button onClick={startOver}>
            <QrCode aria-hidden />
            Show a new QR
          </Button>
        </div>
      ) : (
        <OpenQr shown={shown} intent={intent ?? shown.intent} live={live} onCancel={(id) => cancel.mutate(id)} cancelling={cancel.isPending} cancelError={cancel.error} />
      )}

      {shown !== null && intent !== undefined && (status === "created" || status === "link_sent") ? <HisPaymentForm intentId={intent.id} /> : null}
    </div>
  );
}

function OpenQr({
  shown,
  intent,
  live,
  onCancel,
  cancelling,
  cancelError,
}: {
  shown: CounterQr;
  intent: PaymentIntent;
  live: string;
  onCancel: (intentId: string) => void;
  cancelling: boolean;
  cancelError: unknown;
}) {
  const left = useSecondsLeft(shown.closes_at);
  const amount = rupees(intent.amount_paise);
  return (
    <div className="space-y-3">
      <p className="font-heading text-display-sm tabular">{amount}</p>
      {shown.qr_svg ? (
        // eslint-disable-next-line @next/next/no-img-element -- a server-drawn SVG document, not a remote image
        <img
          src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(shown.qr_svg)}`}
          alt={`UPI QR code for ${amount}`}
          className="size-64 rounded-lg border bg-white p-2"
        />
      ) : (
        <div className="space-y-3">
          <p className="text-body-sm">This QR was already made and can&apos;t be shown again. Cancel it and show a new one.</p>
          <InlineError error={cancelError} title="The QR was not cancelled" />
          <Button variant="outline" onClick={() => onCancel(intent.id)} disabled={cancelling}>
            {cancelling ? <LoaderCircle aria-hidden className="animate-spin" /> : <CircleX aria-hidden />}
            Cancel this QR
          </Button>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone="attention" icon={Timer}>
          {left > 0 ? `Closes in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "Closing"}
        </Pill>
        <Pill tone="neutral" icon={Radio}>
          {live === "live" ? "Live" : "Checking every 5 s"}
        </Pill>
      </div>
      <p className="text-body-sm text-muted-foreground" aria-live="polite">
        Waiting for the patient to pay. This screen shows Paid by itself.
      </p>
    </div>
  );
}

function useSecondsLeft(closesAt: string): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(timer);
  }, []);
  return Math.max(0, Math.round((Date.parse(closesAt) - now) / 1_000));
}

function HisPaymentForm({ intentId }: { intentId: string }) {
  const ids = useId();
  const notify = useToast();
  const queryClient = useQueryClient();
  const [key] = useState(newIdempotencyKey);
  const [method, setMethod] = useState<ExternalPayment["method"]>("card");
  const [receipt, setReceipt] = useState("");
  const [receiptError, setReceiptError] = useState<string | null>(null);
  const record = useMutation({
    mutationFn: () => recordExternalPayment(intentId, { method, his_receipt_ref: receipt.trim() }, key),
    onSuccess: () => notify({ tone: "success", title: "HIS payment recorded", description: "The visit is paid with the HIS receipt number." }),
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.intent(intentId) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.intentsAll }),
      ]),
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!HIS_RECEIPT_PATTERN.test(receipt.trim())) {
      setReceiptError("Enter the receipt number as the HIS printed it: letters, digits and / . _ - only.");
      return;
    }
    setReceiptError(null);
    record.mutate();
  };

  return (
    <form onSubmit={submit} noValidate className="space-y-3 border-t pt-4" aria-labelledby={`${ids}-his`}>
      <div>
        <h3 id={`${ids}-his`} className="font-medium">
          Paid on the HIS instead
        </h3>
        <p className="text-body-sm text-muted-foreground">For cash or a card the HIS took. The HIS receipt number is the proof.</p>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-method`}>How it was paid</Label>
          <select
            id={`${ids}-method`}
            className="h-11 w-full rounded-md border bg-background px-3 text-body-sm"
            value={method}
            onChange={(event) => setMethod(event.target.value as ExternalPayment["method"])}
          >
            <option value="card">Card</option>
            <option value="other">Cash or other</option>
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-receipt`}>HIS receipt number</Label>
          <Input
            id={`${ids}-receipt`}
            value={receipt}
            onChange={(event) => setReceipt(event.target.value)}
            maxLength={100}
            autoComplete="off"
            aria-invalid={receiptError !== null}
            aria-describedby={receiptError ? `${ids}-receipt-error` : undefined}
          />
          {receiptError ? (
            <p id={`${ids}-receipt-error`} className="text-body-sm text-destructive">
              {receiptError}
            </p>
          ) : null}
        </div>
      </div>
      <InlineError
        error={record.error}
        title="The HIS payment was not recorded"
        unknownOutcome={{ title: "We couldn't confirm whether it was recorded", hint: "Record it again: the same request is sent, so it is recorded once." }}
      />
      <Button type="submit" variant="outline" disabled={record.isPending}>
        {record.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
        Record HIS payment
      </Button>
    </form>
  );
}
