"use client";

import { ArrowRightLeft, ChevronsUp, LoaderCircle, RotateCcw } from "lucide-react";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";

import { InlineError } from "@/components/states";
import { useToast } from "@/components/toaster";
import { PRIORITY_REASONS, type PriorityReason, type QueueEntry, type QueueToken } from "@/lib/api/queue";
import type { Doctor } from "@/lib/api/schemas";
import { isOutcomeUnknown } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { Label } from "@slotsense/ui/label";

import { useTokenMoves, type TokenMove } from "./use-token-moves";

/*
 * Move up and Transfer on one waiting token (E13-S03-T05). Move up takes one of the listed reasons; the token is
 * called next. Transfer names another doctor at the branch and a room; the token keeps its label and the patient
 * gets one message naming the room. Nothing changes on screen until the server answers. Targets are 44 px (h-11).
 * Keyboard users keep their place (E13-S03-AC6): an opened form takes focus on its first field, and closing it gives
 * focus back to the button that opened it.
 */

const SELECT = "h-11 w-full rounded-md border bg-background px-3 text-body-sm";
// The API's rule: ASCII letters, digits, spaces, '/' and '-', no dot, so the patient's message shows no link.
const ROOM = /^[A-Za-z0-9][A-Za-z0-9 /-]*$/;
const ROOM_MAX = 20;

export const REASON_LABEL: Record<PriorityReason, string> = {
  elderly: "Elderly",
  disability: "Disability",
  pregnancy: "Pregnancy",
  emergency_referral: "Emergency referral",
};

/** The token's priority reason and room, when it has them. */
export function TokenNotes({ token }: { token: QueueToken }) {
  const notes = [
    token.kind === "priority" && token.priority_reason ? `Priority: ${REASON_LABEL[token.priority_reason]}` : null,
    token.room ? `Room ${token.room}` : null,
  ].filter((each) => each !== null);
  if (notes.length === 0) return null;
  return <p className="text-body-sm font-medium">{notes.join(" · ")}</p>;
}

function MoveUpForm({ token, pending, onMove, onClose }: { token: QueueToken; pending: boolean; onMove: (move: TokenMove) => void; onClose: () => void }) {
  const ids = useId();
  const first = useRef<HTMLSelectElement>(null);
  useEffect(() => first.current?.focus(), []);
  const [reason, setReason] = useState<PriorityReason | "">(token.priority_reason ?? "");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (reason) onMove({ kind: "prioritise", reason });
  };
  return (
    <form onSubmit={submit} className="space-y-3" aria-label={`Move up ${token.label}`}>
      <div className="space-y-1.5">
        <Label htmlFor={`${ids}-reason`}>Reason</Label>
        <select ref={first} id={`${ids}-reason`} className={SELECT} required value={reason} onChange={(e) => setReason(e.target.value as PriorityReason | "")}>
          <option value="">Choose a reason</option>
          {PRIORITY_REASONS.map((each) => (
            <option key={each} value={each}>
              {REASON_LABEL[each]}
            </option>
          ))}
        </select>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" className="h-11 min-w-11" disabled={pending || !reason}>
          {pending ? <LoaderCircle aria-hidden className="size-4 animate-spin" /> : <ChevronsUp aria-hidden className="size-4" />}
          Move up
        </Button>
        <Button type="button" variant="ghost" className="h-11 min-w-11" onClick={onClose}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function TransferForm({
  token,
  doctors,
  pending,
  onMove,
  onClose,
}: {
  token: QueueToken;
  doctors: Doctor[];
  pending: boolean;
  onMove: (move: TokenMove) => void;
  onClose: () => void;
}) {
  const ids = useId();
  const first = useRef<HTMLSelectElement>(null);
  useEffect(() => first.current?.focus(), []);
  const [doctorId, setDoctorId] = useState("");
  const [room, setRoom] = useState("");
  const trimmed = room.trim();
  const roomOk = trimmed.length > 0 && trimmed.length <= ROOM_MAX && ROOM.test(trimmed);
  const others = doctors.filter((each) => each.id !== token.doctor_id);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (doctorId && roomOk) onMove({ kind: "transfer", doctorId, room: trimmed });
  };
  return (
    <form onSubmit={submit} className="space-y-3" aria-label={`Transfer ${token.label}`}>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-doctor`}>To doctor</Label>
          <select ref={first} id={`${ids}-doctor`} className={SELECT} required value={doctorId} onChange={(e) => setDoctorId(e.target.value)}>
            <option value="">Choose a doctor</option>
            {others.map((each) => (
              <option key={each.id} value={each.id}>
                {each.name} · {each.specialty}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-room`}>Room</Label>
          <Input
            id={`${ids}-room`}
            className="h-11"
            required
            maxLength={ROOM_MAX}
            value={room}
            aria-invalid={room !== "" && !roomOk}
            aria-describedby={`${ids}-room-hint`}
            onChange={(e) => setRoom(e.target.value)}
          />
          <p id={`${ids}-room-hint`} className="text-caption text-muted-foreground">
            For example 14 or OPD-2. Up to {ROOM_MAX} letters, digits, spaces, slashes and hyphens.
          </p>
        </div>
      </div>
      <p className="text-body-sm text-muted-foreground">The token keeps its number and place by arrival. The patient gets one message naming the room.</p>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" className="h-11 min-w-11" disabled={pending || !doctorId || !roomOk}>
          {pending ? <LoaderCircle aria-hidden className="size-4 animate-spin" /> : <ArrowRightLeft aria-hidden className="size-4" />}
          Transfer
        </Button>
        <Button type="button" variant="ghost" className="h-11 min-w-11" onClick={onClose}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

export function TokenMoves({ entry, branchId, doctorId, doctors }: { entry: QueueEntry; branchId: string; doctorId: string; doctors: Doctor[] }) {
  const { token } = entry;
  const notify = useToast();
  const [open, setOpen] = useState<"prioritise" | "transfer" | null>(null);
  const moveUpButton = useRef<HTMLButtonElement>(null);
  const transferButton = useRef<HTMLButtonElement>(null);
  const lastOpened = useRef<"prioritise" | "transfer" | null>(null);
  useEffect(() => {
    if (open !== null) lastOpened.current = open;
    else if (lastOpened.current === "prioritise") moveUpButton.current?.focus();
    else if (lastOpened.current === "transfer") transferButton.current?.focus();
  }, [open]);
  const move = useTokenMoves(branchId, doctorId, token.token_id);
  const doctorName = (id: string) => doctors.find((each) => each.id === id)?.name ?? "the doctor";
  const send = (next: TokenMove) =>
    move.mutate(next, {
      onSuccess: (moved) => {
        setOpen(null);
        notify(
          next.kind === "prioritise"
            ? { tone: "success", title: `${moved.label} moved up`, description: `${REASON_LABEL[next.reason]}. Called next.` }
            : { tone: "success", title: `${moved.label} transferred`, description: `To ${doctorName(next.doctorId)}, room ${next.room}.` },
        );
      },
    });
  const unknown = move.isError && isOutcomeUnknown(move.error);
  const retryMove = unknown ? move.variables : undefined;

  return (
    <div className="space-y-3">
      {open === null ? (
        <div className="flex flex-wrap gap-2">
          <Button ref={moveUpButton} className="h-11 min-w-11" variant="outline" aria-label={`Move up ${token.label}`} onClick={() => setOpen("prioritise")}>
            <ChevronsUp aria-hidden className="size-4" />
            Move up
          </Button>
          <Button ref={transferButton} className="h-11 min-w-11" variant="outline" aria-label={`Transfer ${token.label}`} onClick={() => setOpen("transfer")}>
            <ArrowRightLeft aria-hidden className="size-4" />
            Transfer
          </Button>
        </div>
      ) : open === "prioritise" ? (
        <MoveUpForm token={token} pending={move.isPending} onMove={send} onClose={() => setOpen(null)} />
      ) : (
        <TransferForm token={token} doctors={doctors} pending={move.isPending} onMove={send} onClose={() => setOpen(null)} />
      )}
      {move.isError && !unknown ? <InlineError error={move.error} title="Not done" /> : null}
      {retryMove ? (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3 text-sm">
          <p>The connection dropped before the server answered. Retry sends the same request, so the patient is told only once.</p>
          <Button className="h-11 min-w-11" variant="outline" disabled={move.isPending} onClick={() => send(retryMove)}>
            <RotateCcw aria-hidden className="size-4" />
            Retry
          </Button>
        </div>
      ) : null}
    </div>
  );
}
