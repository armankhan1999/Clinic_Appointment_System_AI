"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { isOutcomeUnknown } from "@slotsense/api-client/errors";
import { callNextToken, getQueue, pauseQueue, resumeQueue, setTokenStatus, startConsultation, type DeskAction } from "@/lib/api/queue";
import { LIVE_REFRESH_MS, queryKeys } from "@/lib/query";

/*
 * The doctor's desk on a tablet whose connection may drop (E13-S02-T05; frontend LLD 12.11). Nothing on screen
 * changes until the server answers: there is no optimistic update. Each intent (call next, or one action on one
 * token) keeps its Idempotency-Key until a definite answer, so Retry after a dropped connection sends the same
 * request again and the server answers with the first result instead of calling a second patient. The board
 * refreshes every 30 s and after every answer; the queue event stream is not served yet. Pause and resume
 * (E13-S03-AC3) are intents too: a retried pause keeps its key, and a repeated resume changes nothing.
 */

export type DeskIntent =
  | { kind: "call_next" }
  | { kind: "resume" }
  | { kind: "pause"; minutes: number }
  | { kind: "start" | DeskAction; tokenId: string };

const intentId = (intent: DeskIntent) => ("tokenId" in intent ? `${intent.kind}:${intent.tokenId}` : intent.kind);

/** Mount once per branch and doctor (key the component by both), so a key never moves to another queue. */
export function useDoctorQueue(branchId: string, doctorId: string) {
  const queryClient = useQueryClient();
  const keys = useRef(new Map<string, string>());
  const [unsaved, setUnsaved] = useState<DeskIntent | null>(null);
  const board = useQuery({
    queryKey: queryKeys.queue(branchId, doctorId),
    queryFn: ({ signal }) => getQueue(branchId, doctorId, signal),
    refetchInterval: LIVE_REFRESH_MS,
  });
  const act = useMutation({
    mutationFn: (intent: DeskIntent): Promise<unknown> => {
      const id = intentId(intent);
      const key = keys.current.get(id) ?? crypto.randomUUID();
      keys.current.set(id, key);
      switch (intent.kind) {
        case "call_next":
          return callNextToken(doctorId, branchId, key);
        case "pause":
          return pauseQueue(doctorId, branchId, intent.minutes, key);
        case "resume":
          return resumeQueue(doctorId, branchId);
        case "start":
          return startConsultation(intent.tokenId, key);
        default:
          return setTokenStatus(intent.tokenId, intent.kind, key);
      }
    },
    onSuccess: (_answer, intent) => {
      keys.current.delete(intentId(intent));
      setUnsaved(null);
    },
    onError: (error, intent) => {
      if (isOutcomeUnknown(error)) {
        setUnsaved(intent);
        return;
      }
      keys.current.delete(intentId(intent));
      setUnsaved(null);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.queue(branchId, doctorId) }),
  });
  const retry = () => {
    if (unsaved) act.mutate(unsaved);
  };
  return { board, act, unsaved, retry };
}
