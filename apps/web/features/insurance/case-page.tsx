"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, LoaderCircle } from "lucide-react";
import Link from "next/link";
import { useId, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import { newIdempotencyKey } from "@/lib/api/family";
import { getCase, insuranceKeys, recordStep, timelinePdfUrl, type CaseDetail, type CaseStep, type NewStep } from "@/lib/api/insurance";
import { useWhen } from "@/features/payments/when";
import { formatUtcTimestamp } from "@/lib/dates";
import { Button } from "@slotsense/ui/button";
import { Label } from "@slotsense/ui/label";
import { Textarea } from "@slotsense/ui/textarea";

import { ClockPills, STATUS_LABELS } from "./cases-page";
import { SELECT_CLASS } from "./insurance-settings";

const STEP_LABELS: Record<string, string> = {
  documents_complete: "Documents complete",
  preauth_submitted: "Pre-authorisation requested",
  preauth_decided: "Pre-authorisation decided",
  enhancement_requested: "Enhancement requested",
  final_auth_requested: "Final authorisation requested",
  final_approved: "Final approved",
  discharged: "Discharged",
  status_note: "Status note",
  correction: "Correction",
};
const STEP_CHOICES = [
  "documents_complete",
  "preauth_submitted",
  "preauth_decided",
  "enhancement_requested",
  "final_auth_requested",
  "final_approved",
  "discharged",
  "status_note",
] as const;
const CLOSED = new Set(["settled", "closed"]);

export function CasePage({ caseId }: { caseId: string }) {
  const detail = useQuery({
    queryKey: insuranceKeys.case(caseId),
    queryFn: ({ signal }) => getCase(caseId, signal),
    refetchInterval: 60_000, // the clocks move on by the minute
  });
  return (
    <>
      <PageHeader
        title={detail.data ? `Case ${detail.data.case.reference}` : "Insurance case"}
        description={detail.data ? `${detail.data.case.patient_name} · ${detail.data.case.payer_name} · ${detail.data.case.branch_name}` : undefined}
        actions={
          <>
            <Button asChild variant="outline">
              <Link href="/insurance">All cases</Link>
            </Button>
            {detail.data ? (
              <Button asChild variant="outline">
                <a href={timelinePdfUrl(caseId)} download>
                  <Download aria-hidden /> Export timeline (PDF)
                </a>
              </Button>
            ) : null}
          </>
        }
      />
      <RefetchNotice query={detail} what="this case" />
      {detail.isPending ? (
        <LoadingState label="Loading the case" rows={5} />
      ) : detail.isLoadingError ? (
        <ErrorState what="this case" error={detail.error} onRetry={() => void detail.refetch()} />
      ) : (
        <CaseBody detail={detail.data} />
      )}
    </>
  );
}

function CaseBody({ detail }: { detail: CaseDetail }) {
  const when = useWhen();
  const item = detail.case;
  const numbers = new Map(detail.steps.map((step, index) => [step.id, index + 1]));
  return (
    <div className="grid gap-6 lg:grid-cols-[2fr_1fr]">
      <div className="space-y-6">
        <section aria-labelledby="case-status" className="space-y-2 rounded-xl border bg-card p-4">
          <h2 id="case-status" className="text-title font-semibold">
            {STATUS_LABELS[item.status] ?? item.status}
          </h2>
          <ClockPills item={item} />
          {item.discharge_auth_requested_at ? (
            <p className="text-body-sm">
              Final authorisation requested {when(item.discharge_auth_requested_at)} ({formatUtcTimestamp(item.discharge_auth_requested_at)}). After 3 hours without
              Final approved, extra charges are borne by the insurer (IRDAI para 16(b)).
            </p>
          ) : null}
          {item.preauth_clock?.over && item.preauth_clock.stopped_at === null ? (
            <p className="text-body-sm font-medium">Over 1 hour without a pre-authorisation decision (IRDAI para 15(b)).</p>
          ) : null}
        </section>
        <section aria-labelledby="case-timeline" className="space-y-3 rounded-xl border bg-card p-4">
          <h2 id="case-timeline" className="text-title font-semibold">
            Timeline
          </h2>
          <p className="text-body-sm text-muted-foreground">Times come from the SlotSense AI server clock. An entry never changes; a mistake is corrected by a new entry with a reason.</p>
          {detail.steps.length === 0 ? <p className="text-body-sm">No steps recorded yet.</p> : null}
          <ol className="space-y-3">
            {detail.steps.map((step, index) => (
              <StepItem key={step.id} step={step} number={index + 1} numbers={numbers} />
            ))}
          </ol>
        </section>
      </div>
      <div className="space-y-6">
        {CLOSED.has(item.status) ? (
          <p className="rounded-xl border bg-card p-4 text-body-sm">This case is closed. Its timeline can be exported but no longer changes.</p>
        ) : (
          <StepForm detail={detail} />
        )}
        <section aria-labelledby="case-checklist" className="space-y-2 rounded-xl border bg-card p-4">
          <h2 id="case-checklist" className="font-semibold">
            Documents for this payer
          </h2>
          <p className="text-body-sm text-muted-foreground">The payer&apos;s checklist when the case opened.</p>
          {detail.checklist.length === 0 ? <p className="text-body-sm">The payer lists no documents.</p> : null}
          <ul className="list-disc space-y-1 pl-5 text-body-sm">
            {detail.checklist.map((doc) => (
              <li key={doc.code}>
                {doc.name}
                {doc.required ? "" : " (optional)"}
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  );
}

function StepItem({ step, number, numbers }: { step: CaseStep; number: number; numbers: Map<string, number> }) {
  const when = useWhen();
  return (
    <li className="rounded-lg border p-3">
      <p className="font-medium">
        {number}. {STEP_LABELS[step.event] ?? step.event}
        {step.voided ? <span className="ml-2 text-body-sm font-normal">(voided by a correction)</span> : null}
      </p>
      <p className="text-body-sm text-muted-foreground">
        {when(step.recorded_at)} · {formatUtcTimestamp(step.recorded_at)} · {step.actor} · source: {step.source === "his" ? "HIS" : "desk"}
      </p>
      {step.outcome ? <p className="text-body-sm">Outcome: {step.outcome}</p> : null}
      {step.corrects_event_id ? (
        <p className="text-body-sm">
          Corrects entry {numbers.get(step.corrects_event_id) ?? "?"}. Reason: {step.reason}
        </p>
      ) : null}
      {step.note ? <p className="text-body-sm whitespace-pre-line">Note: {step.note}</p> : null}
    </li>
  );
}

function StepForm({ detail }: { detail: CaseDetail }) {
  const ids = useId();
  const notify = useToast();
  const queryClient = useQueryClient();
  const [key, setKey] = useState(newIdempotencyKey);
  const [mode, setMode] = useState<"step" | "correction">("step");
  const [event, setEvent] = useState<(typeof STEP_CHOICES)[number]>("documents_complete");
  const [outcome, setOutcome] = useState<"approved" | "rejected">("approved");
  const [note, setNote] = useState("");
  const [target, setTarget] = useState("");
  const [reason, setReason] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const correctable = detail.steps.filter((s) => s.event !== "correction" && !s.voided);
  const record = useMutation({
    mutationFn: (step: NewStep) => recordStep(detail.case.id, step, key),
    onSuccess: (saved) => {
      queryClient.setQueryData(insuranceKeys.case(detail.case.id), saved);
      void queryClient.invalidateQueries({ queryKey: insuranceKeys.casesAll });
      setKey(newIdempotencyKey());
      setNote("");
      setReason("");
      setTarget("");
      notify({ tone: "success", title: mode === "correction" ? "Correction recorded" : "Step recorded", description: "Timed by the server clock." });
    },
  });

  function submit(formEvent: FormEvent) {
    formEvent.preventDefault();
    if (mode === "correction") {
      if (!target || !reason.trim()) {
        setProblem("Choose the entry to correct and give the reason.");
        return;
      }
      setProblem(null);
      record.mutate({ event: "correction", corrects_event_id: target, reason: reason.trim() });
      return;
    }
    if (event === "status_note" && !note.trim()) {
      setProblem("Write the note.");
      return;
    }
    setProblem(null);
    record.mutate({
      event,
      ...(event === "preauth_decided" ? { outcome } : {}),
      ...(note.trim() ? { note: note.trim() } : {}),
    });
  }

  const busy = record.isPending;
  return (
    <form onSubmit={submit} noValidate className="space-y-4 rounded-xl border bg-card p-4" aria-labelledby={`${ids}-title`}>
      <h2 id={`${ids}-title`} className="font-semibold">
        Record on this case
      </h2>
      <fieldset className="space-y-1">
        <legend className="sr-only">What to record</legend>
        {(
          [
            ["step", "A step"],
            ["correction", "A correction"],
          ] as const
        ).map(([value, label]) => (
          <label key={value} className="mr-4 inline-flex min-h-11 items-center gap-2 text-body-sm">
            <input type="radio" name={`${ids}-mode`} value={value} checked={mode === value} disabled={busy} onChange={() => setMode(value)} />
            {label}
          </label>
        ))}
      </fieldset>
      {mode === "step" ? (
        <>
          <div className="space-y-1.5">
            <Label htmlFor={`${ids}-event`}>Step</Label>
            <select id={`${ids}-event`} className={SELECT_CLASS} value={event} disabled={busy} onChange={(e) => setEvent(e.target.value as typeof event)}>
              {STEP_CHOICES.map((choice) => (
                <option key={choice} value={choice}>
                  {STEP_LABELS[choice]}
                </option>
              ))}
            </select>
          </div>
          {event === "preauth_decided" ? (
            <div className="space-y-1.5">
              <Label htmlFor={`${ids}-outcome`}>Insurer&apos;s decision</Label>
              <select id={`${ids}-outcome`} className={SELECT_CLASS} value={outcome} disabled={busy} onChange={(e) => setOutcome(e.target.value as typeof outcome)}>
                <option value="approved">Approved</option>
                <option value="rejected">Rejected</option>
              </select>
            </div>
          ) : null}
          <div className="space-y-1.5">
            <Label htmlFor={`${ids}-note`}>{event === "status_note" ? "Note" : "Note (optional)"}</Label>
            <Textarea id={`${ids}-note`} maxLength={1000} value={note} disabled={busy} onChange={(e) => setNote(e.target.value)} />
          </div>
        </>
      ) : (
        <>
          <div className="space-y-1.5">
            <Label htmlFor={`${ids}-target`}>Entry to correct</Label>
            <select id={`${ids}-target`} className={SELECT_CLASS} value={target} disabled={busy} onChange={(e) => setTarget(e.target.value)}>
              <option value="">Choose an entry</option>
              {correctable.map((step) => (
                <option key={step.id} value={step.id}>
                  {`${detail.steps.indexOf(step) + 1}. ${STEP_LABELS[step.event] ?? step.event}`}
                </option>
              ))}
            </select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor={`${ids}-reason`}>Reason for the correction</Label>
            <Textarea id={`${ids}-reason`} maxLength={500} value={reason} disabled={busy} onChange={(e) => setReason(e.target.value)} />
          </div>
        </>
      )}
      {problem ? (
        <p role="alert" className="text-body-sm text-destructive">
          {problem}
        </p>
      ) : null}
      <InlineError title="Nothing was recorded" error={record.error} />
      <Button type="submit" disabled={busy}>
        {busy ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
        {mode === "correction" ? "Record correction" : "Record step"}
      </Button>
    </form>
  );
}
