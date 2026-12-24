"use client";

import { CircleHelp, Coffee, LoaderCircle, Megaphone, Play, RotateCcw } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";

import { EmptyState, ErrorState, InlineError, LoadingState } from "@/components/states";
import { PAUSE_MINUTES, type QueueEntry } from "@/lib/api/queue";
import type { Doctor } from "@/lib/api/schemas";
import { useClinicTimeZone } from "@/lib/clinic-today";
import { formatInstantIn, formatUtcTimestamp } from "@/lib/dates";
import { isOutcomeUnknown } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { Label } from "@slotsense/ui/label";

import { TokenMoves, TokenNotes } from "./token-moves";

import { useDoctorQueue, type DeskIntent } from "./use-doctor-queue";

/*
 * The doctor's queue view (E13-S02-T06): who is with the doctor, who is next, and the recall list, with Call
 * next, Start, Skip, Done and Recall targets of at least 44 x 44 px (h-11). A write whose answer never arrived
 * shows Not saved with Retry, and the screen keeps the server's last known state. Pause takes a break length and
 * stops Call next until it ends or Resume (E13-S03-AC3). People who may move patients (`queue.prioritise`) see
 * every waiting token with Move up and Transfer; others see the next three.
 */

const NEXT_SHOWN = 3;
const ACTION_LABEL: Record<DeskIntent["kind"], string> = {
  call_next: "Call next",
  start: "Start",
  skip: "Skip",
  recall: "Recall",
  done: "Done",
  left: "Left",
  pause: "Pause",
  resume: "Resume",
};
const DEFAULT_BREAK_MINUTES = 15;

function PauseForm({ pending, onPause, onClose }: { pending: boolean; onPause: (minutes: number) => void; onClose: () => void }) {
  const ids = useId();
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => field.current?.focus(), []);
  const [minutes, setMinutes] = useState(String(DEFAULT_BREAK_MINUTES));
  const value = Number(minutes);
  const valid = Number.isInteger(value) && value >= PAUSE_MINUTES.min && value <= PAUSE_MINUTES.max;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (valid) onPause(value);
  };
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-3 rounded-lg border p-3" aria-label="Pause the queue">
      <div className="space-y-1.5">
        <Label htmlFor={`${ids}-minutes`}>Break length in minutes</Label>
        <Input
          ref={field}
          id={`${ids}-minutes`}
          className="h-11 w-32"
          type="number"
          inputMode="numeric"
          min={PAUSE_MINUTES.min}
          max={PAUSE_MINUTES.max}
          step={1}
          required
          value={minutes}
          aria-invalid={!valid}
          aria-describedby={`${ids}-hint`}
          onChange={(e) => setMinutes(e.target.value)}
        />
        <p id={`${ids}-hint`} className="text-caption text-muted-foreground">
          {PAUSE_MINUTES.min} to {PAUSE_MINUTES.max} minutes. Nobody can be called until the break ends or you resume.
        </p>
      </div>
      <div className="flex gap-2">
        <Button type="submit" className="h-11 min-w-11" disabled={pending || !valid}>
          {pending ? <LoaderCircle aria-hidden className="size-4 animate-spin" /> : <Coffee aria-hidden className="size-4" />}
          Start break
        </Button>
        <Button type="button" variant="ghost" className="h-11 min-w-11" onClick={onClose}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function PausedBanner({ until, pending, onResume }: { until: string; pending: boolean; onResume: () => void }) {
  const timeZone = useClinicTimeZone();
  const shown = timeZone ? formatInstantIn(until, timeZone) : formatUtcTimestamp(until);
  return (
    <div role="status" className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3 text-sm">
      <p className="flex items-center gap-2 font-semibold">
        <Coffee aria-hidden className="size-5 shrink-0 text-status-attention" />
        On a break until {shown}. Call next is paused.
      </p>
      <Button className="h-11 min-w-11" variant="outline" disabled={pending} onClick={onResume}>
        Resume now
      </Button>
    </div>
  );
}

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
      <TokenNotes token={entry.token} />
    </div>
  );
}

type Props = {
  branchId: string;
  doctorId: string;
  /** The active doctors to transfer to, when the person may move patients (`queue.prioritise`). */
  movers?: { doctors: Doctor[] } | null;
};

export function DoctorQueue({ branchId, doctorId, movers = null }: Props) {
  const ids = useId();
  const { board, act, unsaved, retry } = useDoctorQueue(branchId, doctorId);
  const [pausing, setPausing] = useState(false);
  const pauseButton = useRef<HTMLButtonElement>(null);
  const cancelPause = () => {
    setPausing(false);
    requestAnimationFrame(() => pauseButton.current?.focus()); // back to the button once it is shown again
  };
  const run = (intent: DeskIntent) => act.mutate(intent, { onSuccess: () => setPausing(false) });
  const busy = act.isPending;
  const failed = act.isError && !isOutcomeUnknown(act.error) ? act.error : null;

  if (board.isPending) return <LoadingState label="Loading the doctor's queue" rows={4} />;
  if (board.isError) return <ErrorState error={board.error} onRetry={() => void board.refetch()} what="the doctor's queue" />;
  const { items: waiting, with_doctor: withDoctor, recall, paused_until: pausedUntil } = board.data;
  const shown = movers ? waiting : waiting.slice(0, NEXT_SHOWN);

  return (
    <div className="space-y-5">
      {unsaved ? <NotSaved intent={unsaved} pending={busy} onRetry={retry} /> : null}
      {failed ? <InlineError error={failed} title="Not done" /> : null}
      {pausedUntil ? <PausedBanner until={pausedUntil} pending={busy} onResume={() => run({ kind: "resume" })} /> : null}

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
        <Button className="h-14 w-full text-title" disabled={busy || waiting.length === 0 || pausedUntil !== null} onClick={() => run({ kind: "call_next" })}>
          {busy && act.variables?.kind === "call_next" ? <LoaderCircle aria-hidden className="size-5 animate-spin" /> : <Megaphone aria-hidden className="size-5" />}
          Call next
        </Button>
        {pausedUntil ? null : pausing ? (
          <PauseForm pending={busy} onPause={(minutes) => run({ kind: "pause", minutes })} onClose={cancelPause} />
        ) : (
          <Button ref={pauseButton} className="h-11 w-full" variant="outline" disabled={busy} onClick={() => setPausing(true)}>
            <Coffee aria-hidden className="size-4" />
            Pause for a break
          </Button>
        )}
      </section>

      <section className="space-y-2" aria-labelledby={`${ids}-next`}>
        <h3 id={`${ids}-next`} className="text-title font-semibold">
          Next ({waiting.length} waiting)
        </h3>
        {waiting.length === 0 ? (
          <EmptyState title="Nobody is waiting" />
        ) : (
          <ol className="space-y-2" aria-label="Next, in call order">
            {shown.map((entry) => (
              <li key={entry.token.token_id} className="space-y-3 rounded-lg border p-3">
                <Patient entry={entry} />
                {movers ? <TokenMoves entry={entry} branchId={branchId} doctorId={doctorId} doctors={movers.doctors} /> : null}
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
