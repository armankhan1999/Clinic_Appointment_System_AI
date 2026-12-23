"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { z } from "zod";

import { getIntent, intentSchema, type IntentDetail } from "@/lib/api/payments";
import { apiRequest } from "@/lib/api/staff-client";
import { queryKeys } from "@/lib/query";
import { isOutcomeUnknown, toApiError } from "@slotsense/api-client/errors";

/*
 * The cashier counter's data (E19-S05-T03; frontend LLD 12.12, backend LLD 8.6). A QR is asked for with an
 * Idempotency-Key that lives as long as the attempt: a request that got no answer is sent again with the same
 * key (the server answers with the intent it made), while an answer that refused it starts a new key, because
 * the server ended that intent at once. Paid comes only from the intent the gateway's webhook closed: the
 * stream says the intent changed and the counter reads it again; whenever the stream is down it reads it every
 * 5 s until the intent is no longer open.
 */

export const counterQrSchema = z.object({
  intent: intentSchema,
  // An SVG document for an <img>; null on a replay, whose QR the gateway made once and never shows again.
  qr_svg: z.string().nullable(),
  closes_at: z.string(),
  replayed: z.boolean(),
});
export type CounterQr = z.infer<typeof counterQrSchema>;

export type ExternalPayment = { method: "card" | "other"; his_receipt_ref: string };

// As the API checks it: letters, digits and / . _ - as HIS systems print them, 1 to 100 characters.
export const HIS_RECEIPT_PATTERN = /^[A-Za-z0-9][A-Za-z0-9/._-]{0,99}$/;

export const STATUS_EVENT = "payment.status_changed";
export const POLL_MS = 5_000;
const OPEN: ReadonlySet<string> = new Set(["created", "link_sent"]);

export const intentEventsUrl = (intentId: string) =>
  `/api/v1/payment-intents/${encodeURIComponent(intentId)}/events`;

export const showCounterQr = (appointmentId: string, idempotencyKey: string) =>
  apiRequest("/counter-qr", counterQrSchema, {
    method: "POST",
    body: { appointment_id: appointmentId },
    idempotencyKey,
  });

/** When the gateway cannot make a fixed-amount QR: the patient gets a payment link instead. */
export const sendPaymentLink = (appointmentId: string, idempotencyKey: string) =>
  apiRequest("/payment-intents", intentSchema, {
    method: "POST",
    body: { appointment_id: appointmentId },
    idempotencyKey,
  });

/** Cash or card the HIS took, with its receipt number; never a "paid" mark for a gateway payment. */
export const recordExternalPayment = (intentId: string, body: ExternalPayment, idempotencyKey: string) =>
  apiRequest(`/payment-intents/${encodeURIComponent(intentId)}/external`, intentSchema, {
    method: "POST",
    body,
    idempotencyKey,
  });

/** Whether a failed write should be sent again with the same Idempotency-Key. */
export function keepsKey(error: unknown): boolean {
  return isOutcomeUnknown(error);
}

/** The refusal's reason (`details.reason` of the problem), such as qr_not_supported or already_open. */
export function reasonOf(error: unknown): string | null {
  const reason = toApiError(error).details.reason;
  return typeof reason === "string" ? reason : null;
}

export function isOpen(detail: IntentDetail | undefined): boolean {
  return detail === undefined || OPEN.has(detail.intent.status);
}

export type LiveState = "off" | "connecting" | "live" | "fallback";

/** The intent's status stream while `intentId` is given; "fallback" whenever the browser has no stream. */
export function useIntentLive(intentId: string | null): LiveState {
  const queryClient = useQueryClient();
  // What the stream of `id` last said; a new intent starts as connecting.
  const [heard, setHeard] = useState<{ id: string; state: "live" | "fallback" } | null>(null);
  useEffect(() => {
    if (intentId === null || typeof EventSource === "undefined") return;
    const source = new EventSource(intentEventsUrl(intentId));
    const onOpen = () => setHeard({ id: intentId, state: "live" });
    const onChange = () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.intent(intentId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.intentsAll });
    };
    const onError = () => setHeard({ id: intentId, state: "fallback" });
    source.addEventListener("open", onOpen);
    source.addEventListener(STATUS_EVENT, onChange);
    source.addEventListener("error", onError);
    return () => {
      source.removeEventListener("open", onOpen);
      source.removeEventListener(STATUS_EVENT, onChange);
      source.removeEventListener("error", onError);
      source.close();
    };
  }, [intentId, queryClient]);
  if (intentId === null) return "off";
  if (typeof EventSource === "undefined") return "fallback";
  return heard?.id === intentId ? heard.state : "connecting";
}

/** The intent on the counter screen: streamed while open, read every 5 s when the stream is down. */
export function useCounterIntent(intentId: string | null) {
  const queryClient = useQueryClient();
  const known = intentId === null ? undefined : queryClient.getQueryData<IntentDetail>(queryKeys.intent(intentId));
  const live = useIntentLive(intentId !== null && isOpen(known) ? intentId : null);
  const query = useQuery({
    queryKey: queryKeys.intent(intentId ?? ""),
    queryFn: ({ signal }) => getIntent(intentId ?? "", signal),
    enabled: intentId !== null,
    refetchInterval: (current) => (isOpen(current.state.data) && live !== "live" ? POLL_MS : false),
  });
  return { query, live };
}
