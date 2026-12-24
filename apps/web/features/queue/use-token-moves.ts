"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";

import { isOutcomeUnknown } from "@slotsense/api-client/errors";
import { prioritiseToken, transferToken, type PriorityReason, type QueueToken } from "@/lib/api/queue";
import { queryKeys } from "@/lib/query";

/*
 * The front desk's moves on one waiting token (E13-S03-AC1, AC2). Moving up is idempotent by state: the same
 * reason again changes nothing. A transfer keeps its Idempotency-Key until a definite answer, so Retry after a
 * dropped connection cannot send the patient a second message; another doctor or room is another request and
 * gets a new key. Both queues are read again after an answer.
 */

export type TokenMove = { kind: "prioritise"; reason: PriorityReason } | { kind: "transfer"; doctorId: string; room: string };

export function useTokenMoves(branchId: string, doctorId: string, tokenId: string) {
  const queryClient = useQueryClient();
  const transferKey = useRef<{ move: string; key: string } | null>(null);
  return useMutation({
    mutationFn: (move: TokenMove): Promise<QueueToken> => {
      if (move.kind === "prioritise") return prioritiseToken(tokenId, move.reason);
      const same = `${move.doctorId}:${move.room}`;
      if (transferKey.current?.move !== same) transferKey.current = { move: same, key: crypto.randomUUID() };
      return transferToken(tokenId, move.doctorId, move.room, transferKey.current.key);
    },
    onSuccess: () => {
      transferKey.current = null;
    },
    onError: (error) => {
      if (!isOutcomeUnknown(error)) transferKey.current = null;
    },
    onSettled: (_token, _error, move) => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.queue(branchId, doctorId) });
      if (move.kind === "transfer") void queryClient.invalidateQueries({ queryKey: queryKeys.queue(branchId, move.doctorId) });
    },
  });
}
