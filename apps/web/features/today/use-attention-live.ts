"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { queryKeys } from "@/lib/query";

/*
 * Live attention panel (E01-S06-T03): the API's stream says when the tickets or alerts this person may settle
 * changed, and the panel reads them again. The stream's scope is the session's branches, decided by the
 * server: the page never names a branch, so it cannot ask for one outside its scope. Without the stream
 * (proxy, lost connection, signed out) the panel keeps its 30 s refresh; the browser reconnects by itself.
 */

export const ATTENTION_EVENTS_URL = "/api/v1/attention/events";
export const ATTENTION_EVENT = "attention";

export type LiveState = "connecting" | "live" | "fallback";

export function useAttentionLive(): LiveState {
  const queryClient = useQueryClient();
  const [state, setState] = useState<LiveState>(() =>
    typeof EventSource === "undefined" ? "fallback" : "connecting",
  );
  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource(ATTENTION_EVENTS_URL);
    const onOpen = () => setState("live");
    const onChange = () => void queryClient.invalidateQueries({ queryKey: queryKeys.attention });
    const onError = () => setState("fallback");
    source.addEventListener("open", onOpen);
    source.addEventListener(ATTENTION_EVENT, onChange);
    source.addEventListener("error", onError);
    return () => {
      source.removeEventListener("open", onOpen);
      source.removeEventListener(ATTENTION_EVENT, onChange);
      source.removeEventListener("error", onError);
      source.close();
    };
  }, [queryClient]);
  return state;
}
