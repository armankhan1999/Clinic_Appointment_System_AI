"use client";

import { CircleHelp, LoaderCircle, Megaphone, Play, RotateCcw } from "lucide-react";
import { useId } from "react";

import { EmptyState, ErrorState, InlineError, LoadingState } from "@/components/states";
import type { QueueEntry } from "@/lib/api/queue";
import { isOutcomeUnknown } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";

import { useDoctorQueue, type DeskIntent } from "./use-doctor-queue";

/*
 * The doctor's queue view (E13-S02-T06): who is with the doctor, who is next, and the recall list, with Call
 * next, Start, Skip, Done and Recall targets of at least 44 x 44 px (h-11). A write whose answer never arrived
 * shows Not saved with Retry, and the screen keeps the server's last known state.
 */

const NEXT_SHOWN = 3;
const ACTION_LABEL: Record<DeskIntent["kind"], string> = {
  call_next: "Call next",
  start: "Start",
  skip: "Skip",
  recall: "Recall",
  done: "Done",
  left: "Left",
};

function NotSaved({ intent, pending, onRetry }: { intent: DeskIntent; pending: boolean; onRetry: () => void }) {
  return (
    <div role="alert" className="flex items-start gap-3 rounded-xl border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3 text-sm">
      <CircleHelp aria-hidden className="mt-0.5 size-5 shrink-0 text-status-attention" />
      <div className="min-w-0 flex-1 space-y-1">
        <p className="font-semibold">Not saved: {ACTION_LABEL[intent.kind]}</p>
        <p>The connection dropped before the server answered. Retry sends the same request, so nobody is called twice.</p>
      </div>
      <Button className="h-11 min-w-11" variant="outline" disabled={pending} onClick={onRetry}>
        {pending ? <LoaderCircle aria-hidden className="size-4 animate-spin" /> : <RotateCcw aria-hidden className="size-4" />}
        Retry
      </Button>
    </div>
  );
}

function Patient({ entry }: { entry: QueueEntry }) {
  return (
    <div className="min-w-0">
      <p className="text-title font-semibold tabular">{entry.token.label}</p>
      <p className="truncate text-body-sm text-muted-foreground">{entry.patient_name ?? "Name not shown"}</p>
    </div>
  );
}

export function DoctorQueue({ branchId, doctorId }: { branchId: string; doctorId: string }) {
  const ids = useId();
  const { board, act, unsaved, retry } = useDoctorQueue(branchId, doctorId);
  const run = (intent: DeskIntent) => act.mutate(intent);
  const busy = act.isPending;
  const failed = act.isError && !isOutcomeUnknown(act.error) ? act.error : null;

  if (board.isPending) return <LoadingState label="Loading the doctor's queue" rows={4} />;
  if (board.isError) return <ErrorState error={board.error} onRetry={() => void board.refetch()} what="the doctor's queue" />;
  const { items: waiting, with_doctor: withDoctor, recall } = board.data;

  return (
    <div className="space-y-5">
      {unsaved ? <NotSaved intent={unsaved} pending={busy} onRetry={retry} /> : null}
      {failed ? <InlineError error={failed} title="Not done" /> : null}

      <section className="space-y-3" aria-labelledby={`${ids}-with`}>
        <h3 id={`${ids}-with`} className="text-title font-semibold">
          With the doctor
        </h3>
        {withDoctor.length === 0 ? (
          <p className="text-body-sm text-muted-foreground">Nobody yet. Call the next patient.</p>
        ) : (
          <ul className="space-y-2">
            {withDoctor.map((entry) => (
              <li key={entry.token.token_id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3">
                <Patient entry={entry} />
                <span className="text-body-sm text-muted-foreground">{entry.token.status === "called" ? "Called" : "In consultation"}</span>
                <div className="flex flex-wrap gap-2">
                  <Button className="h-11 min-w-11" disabled={busy} aria-label={`Start ${entry.token.label}`} onClick={() => run({ kind: "start", tokenId: entry.token.token_id })}>
                    <Play aria-hidden className="size-4" />
                    Start
                  </Button>
                  {entry.token.status === "called" ? (
                    <Button className="h-11 min-w-11" variant="outline" disabled={busy} aria-label={`Skip ${entry.token.label}`} onClick={() => run({ kind: "skip", tokenId: entry.token.token_id })}>
                      Skip
                    </Button>
                  ) : (
                    <Button className="h-11 min-w-11" variant="outline" disabled={busy} aria-label={`Done ${entry.token.label}`} onClick={() => run({ kind: "done", tokenId: entry.token.token_id })}>
                      Done
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
        <Button className="h-14 w-full text-title" disabled={busy || waiting.length === 0} onClick={() => run({ kind: "call_next" })}>
          {busy && act.variables?.kind === "call_next" ? <LoaderCircle aria-hidden className="size-5 animate-spin" /> : <Megaphone aria-hidden className="size-5" />}
          Call next
        </Button>
      </section>

      <section className="space-y-2" aria-labelledby={`${ids}-next`}>
        <h3 id={`${ids}-next`} className="text-title font-semibold">
          Next ({waiting.length} waiting)
        </h3>
        {waiting.length === 0 ? (
          <EmptyState title="Nobody is waiting" />
        ) : (
          <ol className="space-y-2" aria-label="Next, in call order">
            {waiting.slice(0, NEXT_SHOWN).map((entry) => (
              <li key={entry.token.token_id} className="rounded-lg border p-3">
                <Patient entry={entry} />
              </li>
            ))}
          </ol>
        )}
      </section>

      {recall.length > 0 ? (
        <section className="space-y-2" aria-labelledby={`${ids}-recall`}>
          <h3 id={`${ids}-recall`} className="text-title font-semibold">
            Recall list
          </h3>
          <ul className="space-y-2">
            {recall.map((entry) => (
              <li key={entry.token.token_id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3">
                <Patient entry={entry} />
                <div className="flex flex-wrap gap-2">
                  <Button className="h-11 min-w-11" variant="outline" disabled={busy} aria-label={`Recall ${entry.token.label}`} onClick={() => run({ kind: "recall", tokenId: entry.token.token_id })}>
                    Recall
                  </Button>
                  <Button className="h-11 min-w-11" variant="ghost" disabled={busy} aria-label={`Left ${entry.token.label} without being seen`} onClick={() => run({ kind: "left", tokenId: entry.token.token_id })}>
                    Left
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
