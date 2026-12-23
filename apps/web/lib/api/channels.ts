import { z } from "zod";

import {
  apiRequest,
  apiRequestNoContent,
  apiRequestWithEtag,
} from "./staff-client";

/*
 * The hospital's channel accounts and the staff inbox (E03-S01, E03-S08, E03-S11, E10-S07; backend LLD 7.3).
 * A bot token travels in a POST body only, and no answer ever carries it back.
 */

const instant = z.string();

export const accountSchema = z.object({
  id: z.string(),
  channel: z.string(),
  provider: z.string(),
  external_account_id: z.string(),
  display_number: z.string().nullable(),
  branch_id: z.string().nullable(),
  status: z.enum(["setup", "active", "suspended", "disabled"]),
  incoming: z.enum(["active", "awaiting_route_approval", "not_needed"]),
  quality_rating: z.string().nullable(),
  messaging_tier: z.string().nullable(),
  inr_billing_confirmed: z.boolean(),
  sent_last_hour: z.number().int(),
  failed_last_hour: z.number().int(),
  version: z.number().int(),
  updated_at: instant,
});
export type ChannelAccount = z.infer<typeof accountSchema>;

const accountsSchema = z.object({ items: z.array(accountSchema) });

export const inboxItemSchema = z.object({
  ticket_id: z.string(),
  conversation_id: z.string().nullable(),
  channel: z.string().nullable(),
  person_name: z.string().nullable(),
  branch_id: z.string().nullable(),
  reason: z.string(),
  status: z.string(),
  priority: z.string(),
  assigned_to_me: z.boolean(),
  claimed: z.boolean(),
  created_at: instant,
  sla_due_at: instant.nullable(),
  breached: z.boolean(),
});
export type InboxItem = z.infer<typeof inboxItemSchema>;

export const inboxSchema = z.object({
  items: z.array(inboxItemSchema),
  next_cursor: z.string().nullable(),
  server_time: instant,
});
export type InboxPage = z.infer<typeof inboxSchema>;

export const lineSchema = z.object({
  id: z.string(),
  direction: z.enum(["inbound", "outbound"]),
  sender_kind: z.string(),
  kind: z.string(),
  text: z.string().nullable(),
  status: z.string(),
  created_at: instant,
});
export type TranscriptLine = z.infer<typeof lineSchema>;

export const conversationSchema = z.object({
  id: z.string(),
  channel: z.string(),
  status: z.string(),
  ai_active: z.boolean(),
  branch_id: z.string().nullable(),
  person_name: z.string().nullable(),
  claimed: z.boolean(),
  assigned_to_me: z.boolean(),
  reply_window_ends_at: instant.nullable(),
  messages: z.array(lineSchema),
  server_time: instant,
});
export type Conversation = z.infer<typeof conversationSchema>;

const queuedSchema = z.object({ message_id: z.string() });

export type InboxFilter = {
  status: "waiting" | "open" | "claimed";
  mine: boolean;
};

export const getChannelAccounts = (signal?: AbortSignal) =>
  apiRequest("/channel-accounts", accountsSchema, { signal });

export const connectTelegram = (botToken: string, idempotencyKey: string) =>
  apiRequest("/channel-accounts/telegram", accountSchema, {
    method: "POST",
    body: { bot_token: botToken },
    idempotencyKey,
  });

export async function setAccountStatus(
  account: ChannelAccount,
  status: "active" | "disabled",
) {
  return apiRequestWithEtag(
    `/channel-accounts/${encodeURIComponent(account.id)}`,
    accountSchema,
    {
      method: "PATCH",
      body: { status },
      ifMatch: `"${account.version}"`,
    },
  );
}

export const getInbox = (filter: InboxFilter, signal?: AbortSignal) =>
  apiRequest("/inbox", inboxSchema, {
    query: { status: filter.status, mine: filter.mine },
    signal,
  });

export const getConversation = (id: string, signal?: AbortSignal) =>
  apiRequest(`/conversations/${encodeURIComponent(id)}`, conversationSchema, {
    signal,
  });

export const claimConversation = (id: string) =>
  apiRequestNoContent(`/conversations/${encodeURIComponent(id)}/claim`, {
    method: "POST",
  });

export const releaseConversation = (id: string) =>
  apiRequestNoContent(`/conversations/${encodeURIComponent(id)}/release`, {
    method: "POST",
  });

/** `draftId` names the suggested reply the text came from, so the draft is recorded as sent or edited. */
export const replyInConversation = (
  id: string,
  text: string,
  idempotencyKey: string,
  draftId?: string | null,
) =>
  apiRequest(
    `/conversations/${encodeURIComponent(id)}/messages`,
    queuedSchema,
    {
      method: "POST",
      body: draftId ? { text, draft_id: draftId } : { text },
      idempotencyKey,
    },
  );

const replyDraftSchema = z.object({
  id: z.string(),
  text: z.string(),
  status: z.string(),
});
export type ReplyDraft = z.infer<typeof replyDraftSchema>;

/** E10-S09: the assistant drafts; a person reads, edits and sends it. Nothing is sent by this call. */
export const suggestReply = (id: string) =>
  apiRequest(
    `/conversations/${encodeURIComponent(id)}/reply-drafts`,
    replyDraftSchema,
    { method: "POST" },
  );
