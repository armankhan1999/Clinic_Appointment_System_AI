"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  Bot,
  Hand,
  LoaderCircle,
  Send,
  Sparkles,
  Undo2,
} from "lucide-react";
import Link from "next/link";
import { useId, useRef, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import {
  ErrorState,
  InlineError,
  LoadingState,
  RefetchNotice,
} from "@/components/states";
import { useToast } from "@/components/toaster";
import {
  claimConversation,
  getConversation,
  releaseConversation,
  replyInConversation,
  suggestReply,
  type Conversation,
  type TranscriptLine,
} from "@/lib/api/channels";
import { newIdempotencyKey } from "@/lib/api/family";
import { formatRelative } from "@/lib/dates";
import { queryKeys } from "@/lib/query";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Textarea } from "@slotsense/ui/textarea";
import { cn } from "@slotsense/ui/utils";

import { useServerNow } from "./use-inbox";

const MAX_REPLY = 4000;

const SENDER: Record<string, string> = {
  patient: "Patient",
  agent: "Assistant",
  staff: "Staff",
  system: "Notice",
};

export function ConversationView({
  conversationId,
}: {
  conversationId: string;
}) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const conversation = useQuery({
    queryKey: queryKeys.conversation(conversationId),
    queryFn: ({ signal }) => getConversation(conversationId, signal),
    refetchInterval: 15_000,
  });
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({
        queryKey: queryKeys.conversation(conversationId),
      }),
      queryClient.invalidateQueries({ queryKey: queryKeys.inboxAll }),
    ]);
  const claim = useMutation({
    mutationFn: () => claimConversation(conversationId),
    onSuccess: () =>
      notify({
        tone: "success",
        title: "Chat claimed",
        description: "The assistant is quiet until you hand it back.",
      }),
    onSettled: refresh,
  });
  const release = useMutation({
    mutationFn: () => releaseConversation(conversationId),
    onSuccess: () =>
      notify({
        tone: "success",
        title: "Handed back",
        description: "The assistant answers this chat again.",
      }),
    onSettled: refresh,
  });

  return (
    <>
      <Link
        href="/inbox"
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        <ArrowLeft aria-hidden className="size-4" />
        Back to the inbox
      </Link>
      {conversation.isPending ? (
        <LoadingState label="Loading the chat" rows={4} />
      ) : conversation.isLoadingError ? (
        <ErrorState
          what="this chat"
          error={conversation.error}
          onRetry={() => void conversation.refetch()}
        />
      ) : (
        <>
          <PageHeader
            title={conversation.data.person_name ?? "Chat"}
            description={<ChatState chat={conversation.data} />}
            actions={
              conversation.data.assigned_to_me ? (
                <Button
                  variant="outline"
                  disabled={release.isPending}
                  onClick={() => release.mutate()}
                >
                  {release.isPending ? (
                    <LoaderCircle aria-hidden className="animate-spin" />
                  ) : (
                    <Undo2 aria-hidden />
                  )}
                  Hand back to the assistant
                </Button>
              ) : conversation.data.claimed ? null : (
                <Button
                  disabled={claim.isPending}
                  onClick={() => claim.mutate()}
                >
                  {claim.isPending ? (
                    <LoaderCircle aria-hidden className="animate-spin" />
                  ) : (
                    <Hand aria-hidden />
                  )}
                  Claim this chat
                </Button>
              )
            }
          />
          <div className="space-y-4">
            <RefetchNotice query={conversation} what="this chat" />
            <InlineError title="The chat was not claimed" error={claim.error} />
            <InlineError
              title="The chat was not handed back"
              error={release.error}
            />
            <Transcript lines={conversation.data.messages} />
            {conversation.data.assigned_to_me ? (
              <ReplyBox
                chat={conversation.data}
                receivedAt={conversation.dataUpdatedAt}
                onSent={refresh}
              />
            ) : null}
          </div>
        </>
      )}
    </>
  );
}

function ChatState({ chat }: { chat: Conversation }) {
  if (chat.assigned_to_me)
    return <span>You are handling this chat on {chat.channel}.</span>;
  if (chat.claimed)
    return <span>Another staff member is handling this chat.</span>;
  return (
    <span className="inline-flex items-center gap-1.5">
      <Bot aria-hidden className="size-4" />
      {chat.ai_active
        ? "The assistant is answering."
        : "Waiting for a person."}{" "}
      Claim it to reply.
    </span>
  );
}

function Transcript({ lines }: { lines: TranscriptLine[] }) {
  if (lines.length === 0)
    return <p className="text-muted-foreground">No messages yet.</p>;
  return (
    <ol
      aria-label="Messages, oldest first"
      className="space-y-2 rounded-xl border bg-card p-4"
    >
      {lines.map((line) => (
        <li
          key={line.id}
          className={cn(
            "flex",
            line.direction === "outbound" ? "justify-end" : "justify-start",
          )}
        >
          <div
            className={cn(
              "max-w-[80%] rounded-xl px-3 py-2",
              line.direction === "outbound"
                ? "bg-primary-soft text-primary-soft-foreground"
                : "bg-muted",
            )}
          >
            <p className="text-xs font-medium text-muted-foreground">
              {SENDER[line.sender_kind] ?? "Message"} ·{" "}
              {formatRelative(line.created_at)}
              {line.status === "failed" ? " · not delivered" : ""}
            </p>
            <p className="break-words whitespace-pre-wrap">
              {line.text ?? "(no text)"}
            </p>
          </div>
        </li>
      ))}
    </ol>
  );
}

function ReplyBox({
  chat,
  receivedAt,
  onSent,
}: {
  chat: Conversation;
  receivedAt: number;
  onSent: () => unknown;
}) {
  const fieldId = useId();
  const hintId = useId();
  const [text, setText] = useState("");
  const [draftId, setDraftId] = useState<string | null>(null);
  const key = useRef(newIdempotencyKey());
  const now = useServerNow(chat.server_time, receivedAt);
  const windowClosed =
    chat.reply_window_ends_at !== null &&
    new Date(chat.reply_window_ends_at) <= now;
  const send = useMutation({
    mutationFn: (body: string) =>
      replyInConversation(chat.id, body, key.current, draftId),
    onSuccess: () => {
      setText("");
      setDraftId(null);
      key.current = newIdempotencyKey();
      return onSent();
    },
  });
  const suggest = useMutation({
    mutationFn: () => suggestReply(chat.id),
    onSuccess: (draft) => {
      setText(draft.text);
      setDraftId(draft.id);
    },
  });
  const assistantOff =
    isApiError(suggest.error) && suggest.error.code === "AI_DISABLED";
  const blocked =
    isApiError(send.error) && send.error.code === "OUTSIDE_SERVICE_WINDOW";

  function submit(event: FormEvent) {
    event.preventDefault();
    const body = text.trim();
    if (body && !send.isPending) send.mutate(body);
  }

  return (
    <form onSubmit={submit} className="space-y-2 rounded-xl border bg-card p-4">
      <label htmlFor={fieldId} className="font-medium">
        Your reply
      </label>
      <Textarea
        id={fieldId}
        value={text}
        maxLength={MAX_REPLY}
        rows={3}
        aria-describedby={hintId}
        disabled={windowClosed}
        onChange={(event) => setText(event.target.value)}
      />
      <p id={hintId} className="text-sm text-muted-foreground">
        {windowClosed || blocked
          ? "The patient last wrote over 24 hours ago, so WhatsApp allows only approved templates now."
          : draftId
            ? "This is a suggested draft. Check every detail and edit it before you send it."
            : "Your first name is added to the reply. It goes out on the patient's own channel."}
      </p>
      <InlineError
        title="The reply was not sent"
        error={blocked ? null : send.error}
      />
      {assistantOff ? (
        <p role="status" className="text-sm text-muted-foreground">
          The assistant is switched off for your hospital, so it cannot suggest
          replies.
        </p>
      ) : (
        <InlineError title="No reply was suggested" error={suggest.error} />
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          disabled={windowClosed || send.isPending || text.trim() === ""}
        >
          {send.isPending ? (
            <LoaderCircle aria-hidden className="animate-spin" />
          ) : (
            <Send aria-hidden />
          )}
          Send reply
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={windowClosed || suggest.isPending || send.isPending}
          onClick={() => suggest.mutate()}
        >
          {suggest.isPending ? (
            <LoaderCircle aria-hidden className="animate-spin" />
          ) : (
            <Sparkles aria-hidden />
          )}
          Suggest reply
        </Button>
      </div>
    </form>
  );
}
