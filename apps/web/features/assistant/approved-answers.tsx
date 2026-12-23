"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, Clock3, History, LoaderCircle, MessageSquareText, PencilLine, Trash2 } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import {
  approveAnswer,
  approveAnswerChange,
  discardAnswerChange,
  discardAnswerDraft,
  getAnswerVersions,
  getApprovedAnswers,
  proposeAnswer,
  type ApprovedAnswer,
} from "@/lib/api/assistant";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Textarea } from "@slotsense/ui/textarea";

import { assistantKeys } from "./keys";

const MAX_TEXT = 2000;
const when = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" });
const STATUS: Record<string, string> = { approved: "In use", retired: "Earlier text", draft: "Waiting for approval", machine_draft: "Machine draft" };

export function ApprovedAnswersPage() {
  const answers = useQuery({ queryKey: assistantKeys.answers, queryFn: ({ signal }) => getApprovedAnswers(signal) });
  const waiting = answers.data?.items.filter((a) => a.draft !== null).length ?? 0;
  return (
    <>
      <PageHeader
        title="Approved answers"
        description="The assistant gives patients these texts word for word. A changed text is used only after a second staff member approves it."
      />
      <div className="space-y-4">
        <RefetchNotice query={answers} what="the approved answers" />
        {answers.isPending ? (
          <LoadingState label="Loading the approved answers" rows={4} />
        ) : answers.isLoadingError ? (
          <ErrorState what="the approved answers" error={answers.error} onRetry={() => void answers.refetch()} />
        ) : answers.data.items.length === 0 ? (
          <EmptyState
            icon={MessageSquareText}
            title="No answers yet"
            description="Add the hospital's answers in Clinic answers; they appear here for changes and approvals."
          />
        ) : (
          <>
            <p className="text-sm" role="status">
              {waiting === 0 ? "No changes are waiting for approval." : `${waiting} change${waiting === 1 ? " is" : "s are"} waiting for approval.`}
            </p>
            <ul className="space-y-3" aria-label="Approved answers">
              {answers.data.items.map((answer) => (
                <AnswerCard key={answer.id} answer={answer} />
              ))}
            </ul>
          </>
        )}
      </div>
    </>
  );
}

function AnswerCard({ answer }: { answer: ApprovedAnswer }) {
  const ids = useId();
  const queryClient = useQueryClient();
  const notify = useToast();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(answer.text);
  const [showHistory, setShowHistory] = useState(false);
  const refresh = () => queryClient.invalidateQueries({ queryKey: assistantKeys.answers });
  const reloadOnConflict = (error: unknown) => {
    if (isApiError(error) && error.code === "PRECONDITION_FAILED") void refresh();
  };

  const propose = useMutation({
    mutationFn: (value: string) => proposeAnswer(answer, value),
    onSuccess: () => {
      setEditing(false);
      notify({ tone: "success", title: "Change saved for approval", description: "Patients get the current text until someone else approves it." });
      return refresh();
    },
    onError: reloadOnConflict,
  });
  const approve = useMutation({
    mutationFn: (draftId: string) => approveAnswer(answer, draftId),
    onSuccess: () => {
      notify({ tone: "success", title: "New text approved", description: "The assistant uses it from the next message." });
      void queryClient.invalidateQueries({ queryKey: assistantKeys.answerVersions(answer.id) });
      return refresh();
    },
    onError: reloadOnConflict,
  });
  const discard = useMutation({
    mutationFn: () => discardAnswerDraft(answer),
    onSuccess: () => refresh(),
  });
  const ownDraft = isApiError(approve.error) && approve.error.code === "SEGREGATION_OF_DUTIES";
  const approveChange = useMutation({
    mutationFn: () => approveAnswerChange(answer),
    onSuccess: () => {
      notify({ tone: "success", title: "Change approved", description: "The assistant uses it from the next message." });
      return refresh();
    },
    onError: reloadOnConflict,
  });
  const discardChange = useMutation({
    mutationFn: () => discardAnswerChange(answer),
    onSuccess: () => refresh(),
  });
  const ownChange = isApiError(approveChange.error) && approveChange.error.code === "SEGREGATION_OF_DUTIES";
  const isNew = answer.status === "pending";
  const change = answer.pending_change;

  function submit(event: FormEvent) {
    event.preventDefault();
    const value = text.trim();
    if (value === "" || value === answer.text) return;
    propose.mutate(value);
  }

  return (
    <li className="space-y-3 rounded-xl border bg-card p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="font-semibold">{answer.topic}</h2>
          <p className="text-sm text-muted-foreground">
            {answer.locale === "hi" ? "Hindi" : answer.locale === "en" ? "English" : answer.locale} · updated{" "}
            {when.format(new Date(answer.updated_at))}
          </p>
        </div>
        <div className="flex gap-2">
          {!editing && !isNew ? (
            <Button variant="outline" size="sm" onClick={() => (setText(answer.draft?.text ?? answer.text), setEditing(true))}>
              <PencilLine aria-hidden /> Change text
            </Button>
          ) : null}
          <Button
            variant="ghost"
            size="sm"
            aria-expanded={showHistory}
            aria-controls={`${ids}-history`}
            onClick={() => setShowHistory((open) => !open)}
          >
            <History aria-hidden /> {showHistory ? "Hide versions" : "Versions"}
          </Button>
        </div>
      </div>

      <div>
        {isNew ? (
          <p className="flex items-center gap-1.5 text-sm font-medium">
            <Clock3 aria-hidden className="size-4" /> New answer, not used until someone else approves it
          </p>
        ) : (
          <p className="flex items-center gap-1.5 text-sm font-medium text-status-completed">
            <CircleCheck aria-hidden className="size-4" /> In use
          </p>
        )}
        <p className="whitespace-pre-wrap">{answer.text}</p>
        <p className="mt-1 text-sm text-muted-foreground">
          Other names patients use: {answer.aliases.length ? answer.aliases.join(", ") : "none"}
        </p>
      </div>

      {isNew || change ? (
        <div className="space-y-2 rounded-lg border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3">
          <p className="flex items-center gap-1.5 text-sm font-medium">
            <Clock3 aria-hidden className="size-4" />
            {isNew ? "New answer waiting for approval" : "Change waiting for approval"}
            {answer.proposed_by_you ? " (proposed by you: someone else approves it)" : ""}
          </p>
          {change?.delete ? <p>Delete this answer.</p> : null}
          {change?.topic ? (
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 text-sm">
              <dt className="text-muted-foreground">Topic now</dt>
              <dd>{answer.topic}</dd>
              <dt className="text-muted-foreground">Proposed</dt>
              <dd className="font-medium">{change.topic}</dd>
            </dl>
          ) : null}
          {change?.aliases ? (
            <dl className="grid grid-cols-[auto_1fr] gap-x-3 text-sm">
              <dt className="text-muted-foreground">Other names now</dt>
              <dd>{answer.aliases.join(", ") || "none"}</dd>
              <dt className="text-muted-foreground">Proposed</dt>
              <dd className="font-medium">{change.aliases.join(", ") || "none"}</dd>
            </dl>
          ) : null}
          {ownChange ? (
            <p role="alert" className="text-sm text-destructive">
              You proposed this, so another staff member must approve it.
            </p>
          ) : (
            <InlineError title="The change was not approved" error={approveChange.error} />
          )}
          <InlineError title="The change was not removed" error={discardChange.error} />
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={answer.proposed_by_you || approveChange.isPending} onClick={() => approveChange.mutate()}>
              {approveChange.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <CircleCheck aria-hidden />}
              Approve
            </Button>
            <Button size="sm" variant="outline" disabled={discardChange.isPending} onClick={() => discardChange.mutate()}>
              <Trash2 aria-hidden /> {isNew ? "Remove answer" : "Remove change"}
            </Button>
          </div>
        </div>
      ) : null}

      {answer.draft ? (
        <div className="space-y-2 rounded-lg border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3">
          <p className="flex items-center gap-1.5 text-sm font-medium">
            <Clock3 aria-hidden className="size-4" /> Waiting for approval
            {answer.draft.by_you ? " (your change: someone else approves it)" : ""}
          </p>
          <p className="whitespace-pre-wrap">{answer.draft.text}</p>
          {ownDraft ? (
            <p role="alert" className="text-sm text-destructive">
              You wrote this change, so another staff member must approve it.
            </p>
          ) : (
            <InlineError title="The change was not approved" error={approve.error} />
          )}
          <InlineError title="The change was not removed" error={discard.error} />
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={answer.draft.by_you || approve.isPending} onClick={() => answer.draft && approve.mutate(answer.draft.id)}>
              {approve.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <CircleCheck aria-hidden />}
              Approve and use
            </Button>
            <Button size="sm" variant="outline" disabled={discard.isPending} onClick={() => discard.mutate()}>
              <Trash2 aria-hidden /> Remove change
            </Button>
          </div>
        </div>
      ) : null}

      {editing ? (
        <form onSubmit={submit} className="space-y-2">
          <label htmlFor={`${ids}-text`} className="font-medium">
            New text for &quot;{answer.topic}&quot;
          </label>
          <Textarea
            id={`${ids}-text`}
            value={text}
            maxLength={MAX_TEXT}
            rows={4}
            aria-describedby={`${ids}-hint`}
            onChange={(event) => setText(event.target.value)}
          />
          <p id={`${ids}-hint`} className="text-sm text-muted-foreground">
            Up to {MAX_TEXT} characters. Saving replaces any change waiting for approval.
          </p>
          <InlineError title="The change was not saved" error={propose.error} />
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={propose.isPending || text.trim() === "" || text.trim() === answer.text}>
              {propose.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
              Save for approval
            </Button>
            <Button type="button" size="sm" variant="outline" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : null}

      {showHistory ? <Versions id={`${ids}-history`} answerId={answer.id} /> : null}
    </li>
  );
}

function Versions({ id, answerId }: { id: string; answerId: string }) {
  const versions = useQuery({
    queryKey: assistantKeys.answerVersions(answerId),
    queryFn: ({ signal }) => getAnswerVersions(answerId, signal),
  });
  return (
    <div id={id} className="space-y-2 border-t pt-3">
      <h3 className="text-sm font-semibold">Versions</h3>
      {versions.isPending ? (
        <LoadingState label="Loading the versions" rows={2} />
      ) : versions.isLoadingError ? (
        <ErrorState what="the versions" error={versions.error} onRetry={() => void versions.refetch()} />
      ) : versions.data.items.length === 0 ? (
        <p className="text-sm text-muted-foreground">This text has not been changed since approvals started.</p>
      ) : (
        <ol className="space-y-2">
          {versions.data.items.map((version) => (
            <li key={version.id} className="rounded-lg bg-muted/50 p-2 text-sm">
              <p className="font-medium">
                {STATUS[version.status] ?? version.status} · {when.format(new Date(version.approved_at ?? version.created_at))}
              </p>
              <p className="whitespace-pre-wrap">{version.text}</p>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
