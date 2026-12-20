"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { queryKeys } from "@/lib/query";

/*
 * Live inbox (E10-S07-T04): the API's event stream says when the waiting chats changed, and the page reads the
 * inbox again. Without the stream (proxy, lost connection, signed out) the page refreshes every 30 s and says so.
 * Timers always count from the server's clock, so a wrong device clock cannot hide an overdue chat.
 */

export const INBOX_EVENTS_URL = "/api/v1/events?topics=inbox";
export const FALLBACK_REFRESH_MS = 30_000;
const TICK_MS = 15_000;

export type LiveState = "connecting" | "live" | "fallback";

/** Milliseconds to add to the device clock to get the server's clock when `serverTime` was received. */
export function serverOffset(serverTime: string | undefined, receivedAt: number): number {
  if (!serverTime || !receivedAt) return 0;
  const server = new Date(serverTime).getTime();
  return Number.isNaN(server) ? 0 : server - receivedAt;
}

/** A chat is overdue once the server marked it breached or its response time has passed on the server clock. */
export function isOverdue(item: { breached: boolean; sla_due_at: string | null }, now: Date): boolean {
  return item.breached || (item.sla_due_at !== null && new Date(item.sla_due_at).getTime() <= now.getTime());
}

export function useServerNow(serverTime: string | undefined, receivedAt: number): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), TICK_MS);
    return () => window.clearInterval(timer);
  }, []);
  return new Date(now.getTime() + serverOffset(serverTime, receivedAt));
}

/** Subscribes to the inbox stream while the page is open; the browser reconnects by itself. */
export function useInboxLive(): LiveState {
  const queryClient = useQueryClient();
  const [state, setState] = useState<LiveState>(() =>
    typeof EventSource === "undefined" ? "fallback" : "connecting",
  );
  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource(INBOX_EVENTS_URL);
    const onOpen = () => setState("live");
    const onChange = () => void queryClient.invalidateQueries({ queryKey: queryKeys.inboxAll });
    const onError = () => setState("fallback");
    source.addEventListener("open", onOpen);
    source.addEventListener("inbox", onChange);
    source.addEventListener("error", onError);
    return () => {
      source.removeEventListener("open", onOpen);
      source.removeEventListener("inbox", onChange);
      source.removeEventListener("error", onError);
      source.close();
    };
  }, [queryClient]);
  return state;
}
