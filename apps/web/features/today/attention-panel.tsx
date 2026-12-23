"use client";

import { useQuery } from "@tanstack/react-query";
import {
  ArrowRightLeft,
  CircleCheck,
  HeartPulse,
  MapPin,
  MapPinOff,
  MessageCircleQuestion,
  PhoneCall,
  Siren,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { ErrorState, RefetchNotice } from "@/components/states";
import { attentionReasonText, ticketReasonText } from "@/components/status";
import { Button } from "@slotsense/ui/button";
import { Skeleton } from "@slotsense/ui/skeleton";
import { getAttention } from "@/lib/api/endpoints";
import type { Appointment, EmergencyAlert, Ticket } from "@/lib/api/schemas";
import { formatRelative, formatShortDate, formatUtcTimestamp } from "@/lib/dates";
import { LIVE_REFRESH_MS, queryKeys } from "@/lib/query";
import { cn } from "@slotsense/ui/utils";

import { PatientContact } from "./appointment-row";
import { MoveTicketDialog } from "./move-ticket-dialog";
import { useAttentionLive } from "./use-attention-live";
import { useDayActions } from "./use-day-actions";

type Pending =
  | { kind: "alert"; item: EmergencyAlert }
  | { kind: "ticket"; item: Ticket }
  | { kind: "flag"; item: Appointment }
  | null;

function Received({ at, verb = "Received" }: { at: string; verb?: string }) {
  return (
    <time dateTime={at} title={formatUtcTimestamp(at)} className="text-caption text-muted-foreground">
      {verb} {formatRelative(at)}
    </time>
  );
}

/** Where the item belongs; a chat that has not chosen a branch says so in words, not only by colour. */
function BranchLabel({ name, chosen }: { name: string | null; chosen: boolean }) {
  if (!chosen) {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-status-attention-edge bg-card px-2 text-caption font-medium">
        <MapPinOff aria-hidden className="size-3.5" />
        Branch not chosen
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 text-caption text-muted-foreground">
      <MapPin aria-hidden className="size-3.5" />
      {name ?? "Another branch"}
    </span>
  );
}

/** Announces alerts that were not in the last list to screen readers (E01-S06-AC6). */
function NewAlertAnnouncer({ alerts }: { alerts: EmergencyAlert[] }) {
  const seen = useRef<Set<string> | null>(null);
  const [message, setMessage] = useState("");
  useEffect(() => {
    const fresh = seen.current === null ? alerts : alerts.filter((alert) => !seen.current?.has(alert.id));
    seen.current = new Set(alerts.map((alert) => alert.id));
    if (fresh.length === 0) return;
    const where = fresh[0]?.branch_name;
    setMessage(
      fresh.length === 1
        ? `New emergency alert${where ? ` at ${where}` : ""}. Contact the patient now.`
        : `${fresh.length} new emergency alerts. Contact the patients now.`,
    );
  }, [alerts]);
  return (
    <div role="alert" className="sr-only">
      {message}
    </div>
  );
}

function Item({
  icon: Icon,
  tone,
  title,
  children,
  action,
}: {
  icon: LucideIcon;
  tone: "emergency" | "attention";
  title: string;
  children: ReactNode;
  action: ReactNode;
}) {
  return (
    <li
      className={cn(
        "flex flex-col gap-3 rounded-lg border border-l-4 bg-card p-3 sm:flex-row sm:items-center sm:justify-between",
        tone === "emergency" ? "border-l-status-emergency-edge bg-status-emergency-bg" : "border-l-status-attention-edge",
      )}
    >
      <div className="flex min-w-0 gap-3">
        <Icon
          aria-hidden
          className={cn("mt-0.5 size-5 shrink-0", tone === "emergency" ? "text-status-emergency" : "text-status-attention")}
        />
        <div className="min-w-0 space-y-1">
          <p className={cn("font-semibold", tone === "emergency" && "text-status-emergency")}>{title}</p>
          {children}
        </div>
      </div>
      <div className="shrink-0">{action}</div>
    </li>
  );
}

/** Open tickets, unacknowledged emergency alerts and flagged appointments, highlighted at the top (E6-S2-AC3). */
export function AttentionPanel() {
  const query = useQuery({
    queryKey: queryKeys.attention,
    queryFn: ({ signal }) => getAttention(signal),
    refetchInterval: LIVE_REFRESH_MS,
  });
  const actions = useDayActions();
  const live = useAttentionLive();
  const [pending, setPending] = useState<Pending>(null);
  const [moving, setMoving] = useState<Ticket | null>(null);

  const close = () => {
    setPending(null);
    actions.acknowledge.reset();
    actions.resolve.reset();
    actions.clear.reset();
  };

  if (query.isPending) {
    return (
      <div role="status" aria-live="polite">
        <span className="sr-only">Checking for items that need attention</span>
        <Skeleton className="h-20 w-full rounded-xl" />
      </div>
    );
  }

  if (query.isLoadingError) {
    // Never fail silently here: this panel is where emergency alerts appear.
    return <ErrorState what="emergency alerts and help requests" error={query.error} onRetry={() => query.refetch()} />;
  }

  const { alerts, tickets, flagged } = query.data;
  const total = alerts.length + tickets.length + flagged.length;
  // A failed refresh keeps the last list visible and says so; new alerts may be missing from it.
  const refreshProblem = <RefetchNotice query={query} what="emergency alerts and help requests" />;

  if (total === 0) {
    // "Nothing needs attention" would be false reassurance if the last refresh failed.
    return query.isRefetchError ? (
      refreshProblem
    ) : (
      <p role="status" className="flex items-center gap-2 rounded-lg border bg-card px-4 py-3 text-muted-foreground">
        <CircleCheck aria-hidden className="size-5 text-status-booked" />
        Nothing needs attention right now. Emergency alerts and help requests will show up here.
      </p>
    );
  }

  const mutation =
    pending?.kind === "alert" ? actions.acknowledge : pending?.kind === "ticket" ? actions.resolve : actions.clear;

  return (
    <section
      aria-labelledby="attention-heading"
      className="space-y-3 rounded-xl border border-status-attention-edge/50 bg-status-attention-bg/60 p-4"
    >
      {refreshProblem}
      <NewAlertAnnouncer alerts={alerts} />
      <h2 id="attention-heading" className="flex items-center gap-2 text-title font-medium">
        Needs attention
        <span className="rounded-full bg-card px-2 text-body-sm tabular">{total}</span>
      </h2>
      {live === "fallback" ? (
        <p className="text-caption text-muted-foreground">Live updates are paused. This list refreshes every 30 seconds.</p>
      ) : null}
      <ul className="space-y-2">
        {alerts.map((alert) => (
          <Item
            key={`alert-${alert.id}`}
            icon={HeartPulse}
            tone="emergency"
            title="Emergency message: contact the patient now"
            action={
              <Button onClick={() => setPending({ kind: "alert", item: alert })}>Acknowledge</Button>
            }
          >
            <div className="flex flex-wrap items-center gap-2">
              <BranchLabel name={alert.branch_name} chosen={alert.branch_id !== null} />
              {alert.escalated_at ? (
                <span className="inline-flex items-center gap-1 rounded-full bg-status-emergency px-2 text-caption font-medium text-white">
                  <Siren aria-hidden className="size-3.5" />
                  Escalated: not acknowledged in time
                </span>
              ) : null}
            </div>
            {alert.patient ? (
              <PatientContact patient={alert.patient} />
            ) : (
              <p>
                Unregistered Telegram user
                {alert.telegram_user_id !== null ? (
                  <span className="tabular text-muted-foreground"> (Telegram ID {alert.telegram_user_id})</span>
                ) : null}
              </p>
            )}
            <Received at={alert.created_at} />
          </Item>
        ))}

        {tickets.map((ticket) => (
          <Item
            key={`ticket-${ticket.id}`}
            icon={MessageCircleQuestion}
            tone="attention"
            title={ticketReasonText(ticket.reason)}
            action={
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" onClick={() => setMoving(ticket)}>
                  <ArrowRightLeft aria-hidden />
                  Move
                </Button>
                <Button variant="outline" onClick={() => setPending({ kind: "ticket", item: ticket })}>
                  Resolve
                </Button>
              </div>
            }
          >
            <BranchLabel name={ticket.branch_name} chosen={ticket.branch_id !== null} />
            {ticket.patient ? (
              <PatientContact patient={ticket.patient} />
            ) : (
              <p>Patient not identified yet. Open the chat in the inbox to see who it is.</p>
            )}
            <Received at={ticket.created_at} verb="Asked" />
          </Item>
        ))}

        {flagged.map((apt) => (
          <Item
            key={`flag-${apt.id}`}
            icon={PhoneCall}
            tone="attention"
            title={`Call about ${apt.time_label}, ${formatShortDate(apt.date)} with ${apt.doctor_name}`}
            action={
              <Button variant="outline" onClick={() => setPending({ kind: "flag", item: apt })}>
                Clear attention
              </Button>
            }
          >
            <PatientContact patient={apt.patient} />
            <p className="text-body-sm">{attentionReasonText(apt.staff_attention?.reason ?? "")}</p>
            {apt.staff_attention ? <Received at={apt.staff_attention.at} verb="Flagged" /> : null}
          </Item>
        ))}
      </ul>

      <MoveTicketDialog ticket={moving} onClose={() => setMoving(null)} />

      <ConfirmDialog
        open={pending !== null}
        onOpenChange={(open) => (!open ? close() : undefined)}
        title={
          pending?.kind === "alert"
            ? "Acknowledge this emergency alert?"
            : pending?.kind === "ticket"
              ? "Mark this request as resolved?"
              : "Clear the call flag?"
        }
        description={
          pending?.kind === "alert" ? (
            <p>Only acknowledge once someone has contacted the patient or confirmed they are getting help. The alert leaves this list for everyone.</p>
          ) : pending?.kind === "ticket" ? (
            <p>Do this once the patient&apos;s question is handled. Your name is saved as the person who resolved it.</p>
          ) : (
            <p>Do this after you have spoken to the patient. The flag disappears for everyone.</p>
          )
        }
        confirmLabel={pending?.kind === "alert" ? "Acknowledge" : pending?.kind === "ticket" ? "Resolve" : "Clear flag"}
        pending={mutation.isPending}
        error={mutation.error}
        unknownOutcome={{
          title: "We couldn't confirm whether this was saved",
          hint: "Check the attention list before trying again. It is refreshing now.",
        }}
        onConfirm={() => {
          if (!pending) return;
          mutation.mutate(pending.item.id, { onSuccess: close });
        }}
      />
    </section>
  );
}
