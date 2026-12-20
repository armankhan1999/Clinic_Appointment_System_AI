"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleDashed, CircleX, LoaderCircle, MessagesSquare, Send, TriangleAlert } from "lucide-react";
import { useId, useRef, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import { connectTelegram, getChannelAccounts, setAccountStatus, type ChannelAccount } from "@/lib/api/channels";
import { newIdempotencyKey } from "@/lib/api/family";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { can } from "@/lib/permissions";
import { Button } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";

const CHANNEL: Record<string, string> = { whatsapp: "WhatsApp", telegram: "Telegram", sms: "SMS", email: "Email" };
// BotFather's tokens: the bot's number, a colon, then letters, digits, '-' or '_'.
const TOKEN_SHAPE = /^[0-9]{5,20}:[A-Za-z0-9_-]{30,80}$/;

export function ChannelsPage() {
  const session = useSession();
  const manage = can(session.data, "channels.manage");
  const accounts = useQuery({ queryKey: queryKeys.channelAccounts, queryFn: ({ signal }) => getChannelAccounts(signal) });
  const hasTelegram = accounts.data?.items.some((a) => a.channel === "telegram" && a.status !== "disabled") ?? false;

  return (
    <>
      <PageHeader
        title="Messaging channels"
        description="The WhatsApp numbers and Telegram bot patients reach you on, with how each one is doing."
      />
      <div className="space-y-6">
        <RefetchNotice query={accounts} what="your channels" />
        {accounts.isPending ? (
          <LoadingState label="Loading your channels" rows={2} />
        ) : accounts.isLoadingError ? (
          <ErrorState what="your channels" error={accounts.error} onRetry={() => void accounts.refetch()} />
        ) : accounts.data.items.length === 0 ? (
          <EmptyState
            icon={MessagesSquare}
            title="No channel connected yet"
            description="Connect your hospital's Telegram bot below. WhatsApp numbers are connected with SlotSense's help."
          />
        ) : (
          <ul className="space-y-3" aria-label="Connected channels">
            {accounts.data.items.map((account) => (
              <AccountRow key={account.id} account={account} manage={manage} />
            ))}
          </ul>
        )}
        {manage && !hasTelegram && !accounts.isPending ? <TelegramConnect /> : null}
      </div>
    </>
  );
}

function StatusLabel({ account }: { account: ChannelAccount }) {
  if (account.status === "active")
    return (
      <span className="inline-flex items-center gap-1.5 text-status-completed">
        <CircleCheck aria-hidden className="size-4" /> On
      </span>
    );
  if (account.status === "setup")
    return (
      <span className="inline-flex items-center gap-1.5 text-status-attention">
        <CircleDashed aria-hidden className="size-4" /> Being set up
      </span>
    );
  return (
    <span className="inline-flex items-center gap-1.5 text-muted-foreground">
      <CircleX aria-hidden className="size-4" /> {account.status === "suspended" ? "Suspended" : "Off"}
    </span>
  );
}

function AccountRow({ account, manage }: { account: ChannelAccount; manage: boolean }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const toggle = useMutation({
    mutationFn: (status: "active" | "disabled") => setAccountStatus(account, status),
    onSuccess: ({ data }) =>
      notify({
        tone: "success",
        title: data.status === "active" ? "Channel turned on" : "Channel turned off",
        description: data.status === "active" ? "Patients can message you here again." : "Patients' messages here are no longer received.",
      }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.channelAccounts }),
  });
  const failureRate = account.sent_last_hour > 0 ? Math.round((account.failed_last_hour / account.sent_last_hour) * 100) : 0;
  const name = `${CHANNEL[account.channel] ?? account.channel} ${account.display_number ?? account.external_account_id}`;

  return (
    <li className="space-y-3 rounded-xl border bg-card p-4">
      <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
        <div className="space-y-0.5">
          <p className="font-medium">{name}</p>
          <p className="text-sm">
            <StatusLabel account={account} />
          </p>
        </div>
        {manage && account.status !== "setup" && account.status !== "suspended" ? (
          <Button
            variant="outline"
            disabled={toggle.isPending}
            aria-label={`${account.status === "active" ? "Turn off" : "Turn on"} ${name}`}
            onClick={() => toggle.mutate(account.status === "active" ? "disabled" : "active")}
          >
            {toggle.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
            {account.status === "active" ? "Turn off" : "Turn on"}
          </Button>
        ) : null}
      </div>
      <dl className="grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
        <div>
          <dt className="text-muted-foreground">Incoming messages</dt>
          <dd>{account.incoming === "awaiting_route_approval" ? "Waiting for SlotSense to approve" : "Received"}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Sent in the last hour</dt>
          <dd>{account.sent_last_hour}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Not delivered</dt>
          <dd className={failureRate > 5 ? "font-medium text-destructive" : undefined}>
            {account.failed_last_hour} ({failureRate}%)
          </dd>
        </div>
        {account.channel === "whatsapp" ? (
          <div>
            <dt className="text-muted-foreground">Quality and daily limit</dt>
            <dd className={account.quality_rating === "low" ? "font-medium text-destructive" : undefined}>
              {account.quality_rating === "low" ? <TriangleAlert aria-hidden className="mr-1 inline size-4" /> : null}
              {account.quality_rating ?? "Not reported yet"} · {account.messaging_tier ?? "limit not reported"}
            </dd>
          </div>
        ) : null}
      </dl>
      {account.channel === "whatsapp" && !account.inr_billing_confirmed ? (
        <p className="text-sm text-status-attention">
          This number bills in another currency than INR. Move its billing to INR in Meta Business Suite, then connect it again.
        </p>
      ) : null}
      <InlineError title="The channel was not changed" error={toggle.error} />
    </li>
  );
}

function TelegramConnect() {
  const queryClient = useQueryClient();
  const notify = useToast();
  const fieldId = useId();
  const hintId = useId();
  const errorId = useId();
  const [token, setToken] = useState("");
  const [shapeError, setShapeError] = useState<string | null>(null);
  const key = useRef(newIdempotencyKey());
  const connect = useMutation({
    mutationFn: (value: string) => connectTelegram(value, key.current),
    onSuccess: () => {
      setToken("");
      key.current = newIdempotencyKey();
      notify({ tone: "success", title: "Telegram bot connected", description: "Patients' messages arrive once SlotSense approves the bot." });
      return queryClient.invalidateQueries({ queryKey: queryKeys.channelAccounts });
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    const value = token.trim();
    if (!TOKEN_SHAPE.test(value)) {
      setShapeError("This does not look like a bot token. Copy the whole token BotFather gave you.");
      return;
    }
    setShapeError(null);
    connect.mutate(value);
  }

  return (
    <form onSubmit={submit} className="space-y-3 rounded-xl border bg-card p-4" aria-labelledby={`${fieldId}-title`}>
      <h2 id={`${fieldId}-title`} className="text-title font-semibold">
        Connect your Telegram bot
      </h2>
      <div className="space-y-1.5">
        <label htmlFor={fieldId} className="font-medium">
          Bot token
        </label>
        <Input
          id={fieldId}
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={token}
          maxLength={101}
          aria-describedby={shapeError ? `${hintId} ${errorId}` : hintId}
          aria-invalid={shapeError ? true : undefined}
          onChange={(event) => setToken(event.target.value)}
        />
        <p id={hintId} className="text-sm text-muted-foreground">
          From BotFather in Telegram. It is stored encrypted and never shown again.
        </p>
        {shapeError ? (
          <p id={errorId} role="alert" className="text-sm text-destructive">
            {shapeError}
          </p>
        ) : null}
      </div>
      <InlineError title="The bot was not connected" error={connect.error} />
      <Button type="submit" disabled={connect.isPending || token.trim() === ""}>
        {connect.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Send aria-hidden />}
        Connect bot
      </Button>
    </form>
  );
}
