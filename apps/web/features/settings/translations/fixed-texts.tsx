"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, Clock3, Languages, LoaderCircle, PencilLine } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import {
  approveFixedText,
  getFixedTexts,
  proposeFixedText,
  textKeys,
  type FixedText,
  type TextEntry,
  type TextLocale,
  type TextVersion,
} from "@/lib/api/texts";
import { can } from "@/lib/permissions";
import { useSession } from "@/lib/session";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Textarea } from "@slotsense/ui/textarea";

const MAX_TEXT = 2000;
const TRANSLATION: TextLocale = "hi";
const LANGUAGE: Record<string, string> = { en: "English", hi: "Hindi" };

/** What each fixed text is for, in the words staff use; an unknown key shows as itself. */
const PURPOSE: Record<string, string> = {
  menu: "When the assistant is not available",
  fallback: "When something goes wrong",
  handoff: "Passed to staff",
  test_handoff: "Tests and health checks cannot be booked by chat",
  blocked: "A question the assistant cannot help with",
  emergency: "Emergency reply",
  languages_offered: "Languages the assistant offers",
  too_long: "Message too long",
  expired: "Button expired",
  taken: "Time no longer free",
  change: "Patient wants to change a booking",
  staff: "Button: talk to staff",
  confirm: "Button: confirm",
  edit: "Button: change",
  source: "Label before an answer's source",
};

const SOURCE: Record<TextEntry["source"], string> = {
  product: "Standard SlotSense AI text",
  hospital: "Your hospital's text",
  english_stand_in: "Your English text, until a Hindi text is approved",
};

export function FixedTextsPage() {
  const texts = useQuery({
    queryKey: textKeys.list(TRANSLATION),
    queryFn: ({ signal }) => getFixedTexts(TRANSLATION, signal),
  });
  const waiting =
    texts.data?.items.filter((item) => item.english.draft !== null || item.translation?.draft != null).length ?? 0;
  return (
    <>
      <PageHeader
        title="Assistant texts and translations"
        description="The fixed messages the assistant sends, in English and Hindi. A changed text is used only after a second staff member approves it."
      />
      <div className="space-y-4">
        <RefetchNotice query={texts} what="the assistant texts" />
        {texts.isPending ? (
          <LoadingState label="Loading the assistant texts" rows={4} />
        ) : texts.isLoadingError ? (
          <ErrorState what="the assistant texts" error={texts.error} onRetry={() => void texts.refetch()} />
        ) : texts.data.items.length === 0 ? (
          <EmptyState icon={Languages} title="No texts" description="The assistant has no fixed texts to show yet." />
        ) : (
          <>
            <p className="text-sm" role="status">
              {waiting === 0
                ? "No texts are waiting for approval."
                : `${waiting} text${waiting === 1 ? " is" : "s are"} waiting for approval.`}
            </p>
            <ul className="space-y-3" aria-label="Assistant texts">
              {texts.data.items.map((item) => (
                <TextCard key={item.key} item={item} />
              ))}
            </ul>
          </>
        )}
      </div>
    </>
  );
}

function TextCard({ item }: { item: FixedText }) {
  const ids = useId();
  const title = PURPOSE[item.key] ?? item.key;
  return (
    <li className="space-y-3 rounded-xl border bg-card p-4" aria-labelledby={`${ids}-title`}>
      <h2 id={`${ids}-title`} className="font-semibold">
        {title}
      </h2>
      {item.stand_in ? (
        <p className="text-sm text-muted-foreground">
          Patients who write in Hindi get your English text until someone approves a Hindi text.
        </p>
      ) : null}
      <div className="grid gap-3 md:grid-cols-2">
        <Side textKey={item.key} title={title} entry={item.english} />
        {item.translation ? <Side textKey={item.key} title={title} entry={item.translation} /> : null}
      </div>
    </li>
  );
}

function Side({ textKey, title, entry }: { textKey: string; title: string; entry: TextEntry }) {
  const ids = useId();
  const session = useSession();
  const queryClient = useQueryClient();
  const notify = useToast();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(entry.served);
  const [formKey, setFormKey] = useState("");
  const language = LANGUAGE[entry.locale] ?? entry.locale;
  const refresh = () => queryClient.invalidateQueries({ queryKey: textKeys.all });

  const propose = useMutation({
    mutationFn: (value: string) => proposeFixedText(textKey, entry.locale as TextLocale, value, formKey),
    onSuccess: () => {
      setEditing(false);
      notify({
        tone: "success",
        title: "Text saved for approval",
        description: "Patients get the current text until someone else approves it.",
      });
      return refresh();
    },
  });

  function startEditing() {
    setText(entry.draft?.text ?? entry.served);
    setFormKey(crypto.randomUUID()); // one key per filled-in form, so a retry never saves twice
    setEditing(true);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const value = text.trim();
    if (value === "" || value === entry.served) return;
    propose.mutate(value);
  }

  return (
    <section aria-labelledby={`${ids}-language`} className="space-y-2 rounded-lg border p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 id={`${ids}-language`} className="text-sm font-semibold">
            {language}
          </h3>
          <p className="text-sm text-muted-foreground">{SOURCE[entry.source]}</p>
        </div>
        {!editing && can(session.data, "tenant.texts.write") ? (
          <Button variant="outline" size="sm" onClick={startEditing} aria-label={`Change the ${language} text: ${title}`}>
            <PencilLine aria-hidden /> Change
          </Button>
        ) : null}
      </div>
      <p className="flex items-center gap-1.5 text-sm font-medium text-status-completed">
        <CircleCheck aria-hidden className="size-4" /> {entry.source === "english_stand_in" ? "In use (English)" : "Approved"}
      </p>
      <p className="whitespace-pre-wrap" lang={entry.source === "english_stand_in" ? "en" : entry.locale}>
        {entry.served}
      </p>

      {entry.draft ? <Pending draft={entry.draft} locale={entry.locale} onApproved={refresh} /> : null}

      {editing ? (
        <form onSubmit={submit} className="space-y-2">
          <label htmlFor={`${ids}-text`} className="font-medium">
            New {language} text
          </label>
          <Textarea
            id={`${ids}-text`}
            lang={entry.locale}
            value={text}
            maxLength={MAX_TEXT}
            rows={3}
            aria-describedby={`${ids}-hint`}
            onChange={(event) => setText(event.target.value)}
          />
          <p id={`${ids}-hint`} className="text-sm text-muted-foreground">
            Keep the parts in braces, such as {"{number}"}, exactly as they are.
            {textKey === "emergency" ? " The emergency reply must also name 108 and 112." : ""} Saving replaces any
            text waiting for approval.
          </p>
          <InlineError title="The text was not saved" error={propose.error} />
          <div className="flex gap-2">
            <Button
              type="submit"
              size="sm"
              disabled={propose.isPending || text.trim() === "" || text.trim() === entry.served}
            >
              {propose.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
              Save for approval
            </Button>
            <Button type="button" size="sm" variant="outline" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : null}
    </section>
  );
}

function Pending({ draft, locale, onApproved }: { draft: TextVersion; locale: string; onApproved: () => unknown }) {
  const session = useSession();
  const notify = useToast();
  const approve = useMutation({
    mutationFn: () => approveFixedText(draft),
    onSuccess: ({ data }) => {
      const drafted = Object.entries(data.machine_drafts).filter(([, outcome]) => outcome === "drafted").length;
      notify({
        tone: "success",
        title: "Text approved",
        description:
          drafted > 0
            ? "The assistant uses it from the next message. A machine translation is waiting for approval."
            : "The assistant uses it from the next message.",
      });
      return onApproved();
    },
    onError: (error) => {
      if (isApiError(error) && error.code === "PRECONDITION_FAILED") void onApproved();
    },
  });
  const ownDraft = draft.by_you || (isApiError(approve.error) && approve.error.code === "SEGREGATION_OF_DUTIES");
  const machine = draft.status === "machine_draft";
  return (
    <div className="space-y-2 rounded-lg border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3">
      <p className="flex items-center gap-1.5 text-sm font-medium">
        <Clock3 aria-hidden className="size-4" /> Pending approval
        {machine ? " (machine translation: check it before approving)" : ""}
      </p>
      <p className="whitespace-pre-wrap" lang={locale}>
        {draft.text}
      </p>
      {ownDraft ? (
        <p role="alert" className="text-sm text-destructive">
          You wrote this text, so another staff member must approve it.
        </p>
      ) : (
        <InlineError title="The text was not approved" error={approve.error} />
      )}
      {can(session.data, "tenant.texts.approve") ? (
        <Button size="sm" disabled={ownDraft || approve.isPending} onClick={() => approve.mutate()}>
          {approve.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <CircleCheck aria-hidden />}
          Approve and use
        </Button>
      ) : null}
    </div>
  );
}
