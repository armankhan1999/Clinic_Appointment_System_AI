"use client";

import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, CircleCheck, CircleDashed, CircleX, Download, FileSearch, LoaderCircle } from "lucide-react";
import { useId, useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState, RefetchNotice } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import {
  RECONCILIATION_CATEGORIES,
  getReconciliationItems,
  getReconciliationRuns,
  reconciliationCsvUrl,
  resolveReconciliationItem,
  rupees,
  type ReconciliationCategory,
  type ReconciliationItem,
  type ReconciliationItemFilter,
  type ReconciliationRun,
} from "@/lib/api/payments";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { Button } from "@slotsense/ui/button";
import { Label } from "@slotsense/ui/label";
import { Tabs, TabsList, TabsTrigger } from "@slotsense/ui/tabs";
import { Textarea } from "@slotsense/ui/textarea";

import { useWhen } from "./when";

export const CATEGORY_LABELS: Record<ReconciliationCategory, string> = {
  paid_not_booked: "Paid, not booked",
  booked_not_paid: "Booked, not paid",
  missing_his_receipt: "Missing HIS receipt",
  amount_mismatch: "Amount mismatch",
  refund_mismatch: "Refund mismatch",
  settlement_differs: "Settlement differs",
  unknown_payment: "Unknown payment",
};

// Run statuses as text and icon, never colour alone (LLD 12.8).
const RUN_STATUS: Record<string, { label: string; tone: "completed" | "cancelled" | "attention" | "neutral"; icon: typeof CircleCheck }> = {
  running: { label: "Running", tone: "neutral", icon: CircleDashed },
  failed: { label: "Retrying", tone: "attention", icon: CircleAlert },
  completed: { label: "Reconciled", tone: "completed", icon: CircleCheck },
  not_reconciled: { label: "Not reconciled", tone: "cancelled", icon: CircleX },
};

const ITEM_FILTERS: { value: ReconciliationItemFilter; label: string }[] = [
  { value: "open", label: "Open" },
  { value: "resolved", label: "Resolved" },
  { value: "all", label: "All" },
];

const NOTE_LIMIT = 2000;
const amount = (paise: number | null) => (paise === null ? "—" : rupees(paise));

export function ReconciliationPage() {
  const runs = useInfiniteQuery({
    queryKey: queryKeys.reconciliationRuns,
    queryFn: ({ pageParam, signal }) => getReconciliationRuns(pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
  const all = runs.data?.pages.flatMap((page) => page.items) ?? [];
  const [chosen, setChosen] = useState<string | null>(null);
  const run = all.find((each) => each.id === chosen) ?? all[0] ?? null;

  return (
    <>
      <PageHeader
        title="Reconciliation"
        description="Each morning after 06:00 the gateway's report for the previous day is matched with payments, bookings and HIS receipts. Work every gap to closure."
      />
      <RefetchNotice query={runs} what="reconciliation runs" />
      {runs.isPending ? (
        <LoadingState label="Loading reconciliation runs" rows={3} />
      ) : runs.isLoadingError ? (
        <ErrorState what="reconciliation runs" error={runs.error} onRetry={() => void runs.refetch()} />
      ) : run === null ? (
        <EmptyState
          icon={FileSearch}
          title="No reconciliation yet"
          description="The first run appears the morning after a gateway with a settlement report is connected."
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[18rem_1fr]">
          <section aria-labelledby="runs-heading" className="space-y-3">
            <h2 id="runs-heading" className="text-title-sm font-medium">
              Days
            </h2>
            <ul className="space-y-2">
              {all.map((each) => (
                <li key={each.id}>
                  <RunButton run={each} selected={each.id === run.id} onSelect={() => setChosen(each.id)} />
                </li>
              ))}
            </ul>
            {runs.hasNextPage ? (
              <Button variant="outline" disabled={runs.isFetchingNextPage} onClick={() => void runs.fetchNextPage()}>
                {runs.isFetchingNextPage ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
                Show earlier days
              </Button>
            ) : null}
          </section>
          <RunDetail key={run.id} run={run} />
        </div>
      )}
    </>
  );
}

function RunButton({ run, selected, onSelect }: { run: ReconciliationRun; selected: boolean; onSelect: () => void }) {
  const status = RUN_STATUS[run.status] ?? { label: run.status, tone: "neutral" as const, icon: CircleDashed };
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onSelect}
      className="w-full rounded-xl border bg-card p-3 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring aria-pressed:border-primary"
    >
      <span className="block font-medium">{formatDay(run.business_date)}</span>
      <span className="mt-1 flex flex-wrap items-center gap-2 text-body-sm">
        <Pill tone={status.tone} icon={status.icon}>
          {status.label}
        </Pill>
        <span className="text-muted-foreground">
          {run.open_items === 1 ? "1 open gap" : `${run.open_items} open gaps`}
        </span>
      </span>
    </button>
  );
}

function RunDetail({ run }: { run: ReconciliationRun }) {
  const ids = useId();
  const [filter, setFilter] = useState<ReconciliationItemFilter>("open");
  const [category, setCategory] = useState<ReconciliationCategory | null>(null);
  const items = useInfiniteQuery({
    queryKey: queryKeys.reconciliationItems(run.id, filter, category),
    queryFn: ({ pageParam, signal }) => getReconciliationItems(run.id, filter, category, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
  const rows = items.data?.pages.flatMap((page) => page.items) ?? [];
  const status = RUN_STATUS[run.status] ?? { label: run.status, tone: "neutral" as const, icon: CircleDashed };

  return (
    <section aria-labelledby={`${ids}-heading`} className="space-y-4">
      <div className="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
        <div className="space-y-1">
          <h2 id={`${ids}-heading`} className="text-title-sm font-medium">
            {formatDay(run.business_date)}
          </h2>
          <p className="flex flex-wrap items-center gap-2 text-body-sm">
            <Pill tone={status.tone} icon={status.icon}>
              {status.label}
            </Pill>
            {run.status === "failed" ? (
              <span className="text-muted-foreground">The gateway report did not answer; it is tried again every hour.</span>
            ) : null}
            {run.status === "not_reconciled" ? (
              <span className="text-muted-foreground">The report stayed unavailable after 6 retries. SlotSense operations were alerted.</span>
            ) : null}
          </p>
        </div>
        <Button asChild variant="outline">
          <a href={reconciliationCsvUrl(run.id)} download>
            <Download aria-hidden />
            Export CSV
          </a>
        </Button>
      </div>
      <div className="flex flex-col gap-3 md:flex-row md:items-end">
        <Tabs value={filter} onValueChange={(value) => setFilter(value as ReconciliationItemFilter)}>
          <TabsList aria-label="Show gaps">
            {ITEM_FILTERS.map((each) => (
              <TabsTrigger key={each.value} value={each.value}>
                {each.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-category`}>Category</Label>
          <select
            id={`${ids}-category`}
            className="h-11 w-full rounded-md border bg-background px-3 text-body-sm md:w-64"
            value={category ?? ""}
            onChange={(e) => setCategory(e.target.value === "" ? null : (e.target.value as ReconciliationCategory))}
          >
            <option value="">All categories</option>
            {RECONCILIATION_CATEGORIES.map((each) => (
              <option key={each} value={each}>
                {CATEGORY_LABELS[each]}
                {run.counts[each] ? ` (${run.counts[each]})` : ""}
              </option>
            ))}
          </select>
        </div>
      </div>
      <RefetchNotice query={items} what="gaps" />
      {items.isPending ? (
        <LoadingState label="Loading gaps" rows={3} />
      ) : items.isLoadingError ? (
        <ErrorState what="gaps" error={items.error} onRetry={() => void items.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState
          icon={CircleCheck}
          title={filter === "open" ? "No open gaps" : "Nothing here"}
          description={filter === "open" ? "Every item of this day matched, or each gap was resolved." : "Try another filter."}
        />
      ) : (
        <ul className="space-y-3" aria-label="Gaps">
          {rows.map((item) => (
            <GapRow key={item.id} item={item} />
          ))}
        </ul>
      )}
      {items.hasNextPage ? (
        <Button variant="outline" disabled={items.isFetchingNextPage} onClick={() => void items.fetchNextPage()}>
          {items.isFetchingNextPage ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
          Show more
        </Button>
      ) : null}
    </section>
  );
}

function GapRow({ item }: { item: ReconciliationItem }) {
  const ids = useId();
  const when = useWhen();
  const notify = useToast();
  const session = useSession();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const [noteError, setNoteError] = useState<string | null>(null);
  const me = session.data?.user.id ?? null;
  const resolve = useMutation({
    mutationFn: () => {
      if (me === null) throw new Error("Your session is still loading. Try again.");
      return resolveReconciliationItem(item, me, note.trim());
    },
    onSuccess: () => {
      setOpen(false);
      setNote("");
      notify({ tone: "success", title: "Gap resolved", description: "Your note is kept with the gap. The audit log records who resolved it." });
    },
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.reconciliationItemsAll }),
        queryClient.invalidateQueries({ queryKey: queryKeys.reconciliationRuns }),
      ]),
  });
  const label = CATEGORY_LABELS[item.category as ReconciliationCategory] ?? item.category;
  const resolved = item.status === "resolved";

  return (
    <li className="space-y-2 rounded-xl border bg-card p-4">
      <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
        <div className="space-y-1">
          <p className="flex flex-wrap items-center gap-2 font-medium">
            {label}
            {item.aged ? (
              <Pill tone="attention" icon={CircleAlert}>
                Open over 2 working days
              </Pill>
            ) : null}
            {resolved ? (
              <Pill tone="completed" icon={CircleCheck}>
                Resolved
              </Pill>
            ) : null}
          </p>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-body-sm">
            <dt className="text-muted-foreground">Expected</dt>
            <dd>{amount(item.expected_paise)}</dd>
            <dt className="text-muted-foreground">Gateway</dt>
            <dd>{amount(item.actual_paise)}</dd>
            {item.provider_payment_id ? (
              <>
                <dt className="text-muted-foreground">Gateway id</dt>
                <dd className="break-all font-mono text-body-xs">{item.provider_payment_id}</dd>
              </>
            ) : null}
            <dt className="text-muted-foreground">Found</dt>
            <dd>{when(item.created_at)}</dd>
          </dl>
          {resolved && item.resolution_note ? (
            <p className="text-body-sm">
              <span className="text-muted-foreground">Note: </span>
              {item.resolution_note}
              {item.resolved_at ? <span className="text-muted-foreground"> · {when(item.resolved_at)}</span> : null}
            </p>
          ) : null}
        </div>
        {!resolved ? <Button onClick={() => setOpen(true)}>Resolve</Button> : null}
      </div>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={`Resolve this gap: ${label}?`}
        description="You become its owner. Say what you found and what was done; the note is kept in the audit log."
        confirmLabel="Resolve gap"
        pending={resolve.isPending}
        error={resolve.error}
        onConfirm={() => {
          const text = note.trim();
          if (text === "") {
            setNoteError("Write what you found and what was done.");
            return;
          }
          if (text.length > NOTE_LIMIT) {
            setNoteError(`Keep the note under ${NOTE_LIMIT} characters.`);
            return;
          }
          setNoteError(null);
          resolve.mutate();
        }}
      >
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-note`}>Resolution note</Label>
          <Textarea
            id={`${ids}-note`}
            value={note}
            maxLength={NOTE_LIMIT}
            rows={4}
            aria-invalid={noteError !== null}
            aria-describedby={noteError ? `${ids}-note-error` : undefined}
            onChange={(e) => setNote(e.target.value)}
          />
          {noteError ? (
            <p id={`${ids}-note-error`} role="alert" className="text-body-sm text-destructive">
              {noteError}
            </p>
          ) : null}
        </div>
      </ConfirmDialog>
    </li>
  );
}

/** A business date (YYYY-MM-DD) as the hospital writes it, without moving it across zones. */
function formatDay(isoDate: string): string {
  const [year, month, day] = isoDate.split("-").map(Number);
  return new Intl.DateTimeFormat("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }).format(
    new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, day ?? 1)),
  );
}
