"use client";

import { useQuery } from "@tanstack/react-query";
import { Clock, Inbox as InboxIcon, Radio, RefreshCw, TriangleAlert, UserCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState, RefetchNotice } from "@/components/states";
import { getInbox, type InboxFilter, type InboxItem } from "@/lib/api/channels";
import { formatRelative } from "@/lib/dates";
import { queryKeys } from "@/lib/query";
import { cn } from "@slotsense/ui/utils";

import { FALLBACK_REFRESH_MS, isOverdue, useInboxLive, useServerNow } from "./use-inbox";

const REASONS: Record<string, string> = {
  patient_requested: "Asked for a person",
  agent_failed: "Assistant could not help",
  emergency: "Possible emergency",
  complaint: "Complaint",
};

const FILTERS: { label: string; value: InboxFilter }[] = [
  { label: "Waiting", value: { status: "waiting", mine: false } },
  { label: "Not claimed", value: { status: "open", mine: false } },
  { label: "Mine", value: { status: "claimed", mine: true } },
];

export function InboxList() {
  const [filter, setFilter] = useState<InboxFilter>(FILTERS[0].value);
  const live = useInboxLive();
  const inbox = useQuery({
    queryKey: queryKeys.inbox(filter.status, filter.mine),
    queryFn: ({ signal }) => getInbox(filter, signal),
    refetchInterval: live === "live" ? false : FALLBACK_REFRESH_MS,
  });
  const now = useServerNow(inbox.data?.server_time, inbox.dataUpdatedAt);

  return (
    <>
      <PageHeader
        title="Inbox"
        description="Chats the assistant handed to a person. Claim one to reply; the assistant stays quiet until you hand it back."
      />
      <p role="status" className="mb-3 inline-flex items-center gap-1.5 text-sm text-muted-foreground">
        {live === "live" ? (
          <>
            <Radio aria-hidden className="size-4" />
            Live
          </>
        ) : (
          <>
            <RefreshCw aria-hidden className="size-4" />
            Updating every 30 s
          </>
        )}
      </p>
      <div role="group" aria-label="Show" className="mb-4 flex flex-wrap gap-2">
        {FILTERS.map((option) => {
          const selected = option.value.status === filter.status && option.value.mine === filter.mine;
          return (
            <button
              key={option.label}
              type="button"
              aria-pressed={selected}
              onClick={() => setFilter(option.value)}
              className={cn(
                "rounded-full border px-3 py-1.5 text-sm font-medium transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
                selected ? "border-primary bg-primary text-primary-foreground" : "border-border bg-card hover:bg-muted",
              )}
            >
              {option.label}
            </button>
          );
        })}
      </div>
      <div className="space-y-3">
        <RefetchNotice query={inbox} what="the inbox" />
        {inbox.isPending ? (
          <LoadingState label="Loading the inbox" rows={3} />
        ) : inbox.isLoadingError ? (
          <ErrorState what="the inbox" error={inbox.error} onRetry={() => void inbox.refetch()} />
        ) : inbox.data.items.length === 0 ? (
          <EmptyState
            icon={InboxIcon}
            title="Nobody is waiting"
            description="When the assistant hands a chat to a person, it appears here."
          />
        ) : (
          <ul className="space-y-2" aria-label="Chats waiting for a person">
            {inbox.data.items.map((item) => (
              <InboxRow key={item.ticket_id} item={item} now={now} />
            ))}
          </ul>
        )}
      </div>
    </>
  );
}

function InboxRow({ item, now }: { item: InboxItem; now: Date }) {
  const overdue = isOverdue(item, now);
  const body = (
    <div
      className={cn(
        "flex flex-col gap-2 rounded-xl border border-l-4 bg-card p-4 md:flex-row md:items-center md:justify-between",
        overdue ? "border-l-destructive" : "border-l-primary",
      )}
    >
      <div className="space-y-1">
        <p className="font-medium">{item.person_name ?? "Unknown person"}</p>
        <p className="text-sm text-muted-foreground">
          {REASONS[item.reason] ?? "Needs a person"} · {item.channel ?? "chat"} · waiting{" "}
          {formatRelative(item.created_at, now).replace(" ago", "")}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-3 text-sm">
        {item.claimed ? (
          <span className="inline-flex items-center gap-1.5 text-muted-foreground">
            <UserCheck aria-hidden className="size-4" />
            {item.assigned_to_me ? "Claimed by you" : "Claimed"}
          </span>
        ) : null}
        {item.sla_due_at ? (
          <span
            className={cn("inline-flex items-center gap-1.5", overdue ? "font-medium text-destructive" : "text-muted-foreground")}
          >
            {overdue ? <TriangleAlert aria-hidden className="size-4" /> : <Clock aria-hidden className="size-4" />}
            {overdue ? "Response overdue" : `Respond ${formatRelative(item.sla_due_at, now)}`}
          </span>
        ) : null}
      </div>
    </div>
  );
  return (
    <li>
      {item.conversation_id ? (
        <Link
          href={`/inbox/${encodeURIComponent(item.conversation_id)}`}
          className="block rounded-xl focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        >
          {body}
        </Link>
      ) : (
        body
      )}
    </li>
  );
}
