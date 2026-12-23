"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleX, CreditCard, LoaderCircle, TriangleAlert } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useId, useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import { StepUpNotice, needsFreshSignIn } from "@/features/staff/step-up";
import { newIdempotencyKey } from "@/lib/api/family";
import { disconnectGateway, getGatewayAccounts, startRazorpayConnect, type GatewayAccount } from "@/lib/api/payments";
import { queryKeys } from "@/lib/query";
import { Button } from "@slotsense/ui/button";

import { useWhen } from "./when";

// What the OAuth callback says when it sends the browser back here (payments/api/staff.py).
const OUTCOME: Record<string, { title: string; text: string; ok: boolean }> = {
  connected: { title: "Razorpay connected", text: "Patients can now pay through your hospital's Razorpay account.", ok: true },
  failed: { title: "Razorpay was not connected", text: "Razorpay did not approve the connection. Start again, or ask your Razorpay admin.", ok: false },
  try_again: { title: "The connection timed out", text: "Nothing was saved. Start the connection again.", ok: false },
};

export function GatewaySection() {
  const ids = useId();
  const outcome = OUTCOME[useSearchParams().get("gateway") ?? ""];
  const accounts = useQuery({ queryKey: queryKeys.gatewayAccounts, queryFn: ({ signal }) => getGatewayAccounts(signal) });
  const connected = accounts.data?.some((account) => account.status === "active") ?? false;

  return (
    <section aria-labelledby={`${ids}-title`} className="space-y-4 rounded-xl border bg-card p-4">
      <div className="space-y-1">
        <h2 id={`${ids}-title`} className="text-title font-semibold">
          Payment gateway
        </h2>
        <p className="text-body-sm text-muted-foreground">
          Your hospital&apos;s own Razorpay account takes the payments. SlotSense AI never sees or stores its API key.
        </p>
      </div>
      {outcome ? (
        <div role="status" className="flex gap-3 rounded-lg border p-3 text-body-sm">
          {outcome.ok ? (
            <CircleCheck aria-hidden className="mt-0.5 size-5 shrink-0 text-status-completed" />
          ) : (
            <TriangleAlert aria-hidden className="mt-0.5 size-5 shrink-0 text-status-attention" />
          )}
          <div>
            <p className="font-semibold">{outcome.title}</p>
            <p>{outcome.text}</p>
          </div>
        </div>
      ) : null}
      <RefetchNotice query={accounts} what="your payment gateway" />
      {accounts.isPending ? (
        <LoadingState label="Loading your payment gateway" rows={1} />
      ) : accounts.isLoadingError ? (
        <ErrorState what="your payment gateway" error={accounts.error} onRetry={() => void accounts.refetch()} />
      ) : accounts.data.length === 0 ? (
        <EmptyState
          icon={CreditCard}
          title="No payment gateway connected"
          description="Connect your hospital's Razorpay account to take payments for bookings."
        />
      ) : (
        <ul className="space-y-3" aria-label="Gateway accounts">
          {accounts.data.map((account) => (
            <AccountRow key={account.id} account={account} />
          ))}
        </ul>
      )}
      {!accounts.isPending && !connected ? <ConnectButton /> : null}
    </section>
  );
}

function AccountRow({ account }: { account: GatewayAccount }) {
  const when = useWhen();
  const notify = useToast();
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const disconnect = useMutation({
    mutationFn: () => disconnectGateway(account),
    onSuccess: () => {
      setConfirming(false);
      notify({ tone: "success", title: "Razorpay disconnected", description: "New payment requests stop now. Links already sent can still be paid." });
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.gatewayAccounts }),
  });
  const active = account.status === "active";

  return (
    <li className="space-y-2 rounded-lg border p-3">
      <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
        <div className="space-y-0.5">
          <p className="font-medium">
            {account.provider === "razorpay" ? "Razorpay" : account.provider} · {account.merchant_account_id}
          </p>
          <p className="inline-flex items-center gap-1.5 text-body-sm">
            {active ? (
              <>
                <CircleCheck aria-hidden className="size-4 text-status-completed" /> Connected
                {account.last_verified_at ? `, last verified ${when(account.last_verified_at)}` : `, ${when(account.connected_at)}`}
              </>
            ) : (
              <>
                <CircleX aria-hidden className="size-4 text-muted-foreground" /> Disconnected
                {account.revoked_at ? ` ${when(account.revoked_at)}` : ""}
              </>
            )}
          </p>
          {active && account.incoming === "awaiting_route_approval" ? (
            <p className="text-body-sm text-status-attention">Waiting for SlotSense to approve its payment updates.</p>
          ) : null}
        </div>
        {active ? (
          <Button variant="outline" onClick={() => setConfirming(true)}>
            Disconnect
          </Button>
        ) : null}
      </div>
      {needsFreshSignIn(disconnect.error) ? <StepUpNotice /> : null}
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title="Disconnect Razorpay?"
        description="New bookings stop taking online payment and follow your gateway-down rule. Links already sent can still be paid, and refunds still settle."
        confirmLabel="Disconnect"
        destructive
        pending={disconnect.isPending}
        error={needsFreshSignIn(disconnect.error) ? null : disconnect.error}
        onConfirm={() => disconnect.mutate()}
      />
    </li>
  );
}

function ConnectButton() {
  const [key] = useState(newIdempotencyKey);
  const connect = useMutation({
    mutationFn: () => startRazorpayConnect(key),
    // The browser leaves for Razorpay, which sends it back to the callback and then here.
    onSuccess: ({ authorize_url }) => window.location.assign(authorize_url),
  });
  return (
    <div className="space-y-3">
      <Button disabled={connect.isPending || connect.isSuccess} onClick={() => connect.mutate()}>
        {connect.isPending || connect.isSuccess ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
        Connect Razorpay
      </Button>
      {needsFreshSignIn(connect.error) ? <StepUpNotice /> : <InlineError title="Razorpay could not be opened" error={connect.error} />}
    </div>
  );
}
