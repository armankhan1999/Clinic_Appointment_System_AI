"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, LoaderCircle, Monitor, MonitorCheck, MonitorOff, MonitorSmartphone, Plus } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { EmptyState, InlineError, LoadingState } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import { createDisplay, listDisplays, pairDisplay, revokeDisplay, ROOM_RULE, type DisplayScreen } from "@/lib/api/displays";
import { formatRelative } from "@/lib/dates";
import { queryKeys } from "@/lib/query";
import { isOutcomeUnknown } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Field, FieldDescription, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";

/*
 * Waiting-hall screens of one branch (E13-S04-AC1, AC4; frontend LLD 12.5). The admin creates a screen for
 * chosen rooms, opens its address on the TV, and types here the 6-digit code the TV shows: the admin types,
 * not the TV, because waiting-hall TVs have no keyboard. A create keeps its Idempotency-Key until a definite
 * answer, so Retry after a dropped connection cannot make a second screen.
 */

const STATUS: Record<DisplayScreen["status"], { label: string; tone: "attention" | "booked" | "neutral"; icon: typeof Monitor }> = {
  pairing: { label: "Waiting for its code", tone: "attention", icon: MonitorSmartphone },
  active: { label: "Showing the queue", tone: "booked", icon: MonitorCheck },
  revoked: { label: "Removed", tone: "neutral", icon: MonitorOff },
};

/** The rooms typed as "14, 15, OPD-3": the wrong ones are named back, so nothing is dropped silently. */
export function parseRooms(text: string): { rooms: string[]; wrong: string[] } {
  const typed = text
    .split(",")
    .map((room) => room.trim())
    .filter(Boolean);
  return { rooms: [...new Set(typed.filter((room) => ROOM_RULE.test(room)))], wrong: typed.filter((room) => !ROOM_RULE.test(room)) };
}

function NewScreenForm({ branchId }: { branchId: string }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const key = useRef<string | null>(null);
  const [roomsError, setRoomsError] = useState<string | null>(null);
  const create = useMutation({
    mutationFn: (input: { name: string; rooms: string[] }) => {
      key.current ??= crypto.randomUUID();
      return createDisplay({ branch_id: branchId, ...input }, key.current);
    },
    onSuccess: (screen) => {
      key.current = null;
      notify({ tone: "success", title: "Screen created", description: `Open its address on the TV: ${screen.name}` });
      void queryClient.invalidateQueries({ queryKey: queryKeys.displays(branchId) });
    },
    onError: (error) => {
      if (!isOutcomeUnknown(error)) key.current = null;
    },
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const { rooms, wrong } = parseRooms(String(data.get("rooms") ?? ""));
    if (wrong.length > 0) {
      setRoomsError(`Check ${wrong.join(", ")}: a room uses letters, digits, spaces, "/" and "-" only, at most 20.`);
      return;
    }
    setRoomsError(null);
    create.mutate({ name: String(data.get("name") ?? "").trim(), rooms }, { onSuccess: () => form.reset() });
  };
  return (
    <form onSubmit={submit} className="grid gap-4 sm:grid-cols-[1fr_1fr_auto] sm:items-end" aria-label="New screen">
      <Field>
        <FieldLabel htmlFor="screen-name">Screen name</FieldLabel>
        <Input id="screen-name" name="name" required maxLength={120} placeholder="Ground floor hall" disabled={create.isPending} />
      </Field>
      <Field data-invalid={roomsError ? true : undefined}>
        <FieldLabel htmlFor="screen-rooms">
          Rooms <span className="text-muted-foreground">(optional)</span>
        </FieldLabel>
        <Input
          id="screen-rooms"
          name="rooms"
          maxLength={2000}
          placeholder="14, 15"
          disabled={create.isPending}
          aria-invalid={roomsError ? true : undefined}
          aria-describedby="screen-rooms-hint"
        />
        <FieldDescription id="screen-rooms-hint" className={roomsError ? "text-destructive" : undefined}>
          {roomsError ?? "Separate rooms with commas. Leave empty to show the whole branch."}
        </FieldDescription>
      </Field>
      <Button type="submit" disabled={create.isPending}>
        {create.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Plus aria-hidden />}
        Create screen
      </Button>
      <InlineError
        error={create.error}
        title="The screen was not created"
        className="sm:col-span-3"
        unknownOutcome={{ title: "We could not confirm the screen", hint: "Check the list below before you create it again." }}
      />
    </form>
  );
}

function PairForm({ screen }: { screen: DisplayScreen }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const pair = useMutation({
    mutationFn: (code: string) => pairDisplay(screen.id, code),
    onSuccess: (paired) => {
      notify({ tone: "success", title: "Screen paired", description: `${paired.name} now shows the queue.` });
      void queryClient.invalidateQueries({ queryKey: queryKeys.displays(screen.branch_id) });
    },
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    pair.mutate(String(new FormData(event.currentTarget).get("code") ?? "").trim());
  };
  const codeId = `pair-code-${screen.id}`;
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-3" aria-label={`Pair ${screen.name}`}>
      <Field className="w-40">
        <FieldLabel htmlFor={codeId}>Code on the TV</FieldLabel>
        <Input
          id={codeId}
          name="code"
          required
          inputMode="numeric"
          autoComplete="off"
          pattern="[0-9]{6}"
          minLength={6}
          maxLength={6}
          className="tabular tracking-widest"
          disabled={pair.isPending}
        />
      </Field>
      <Button type="submit" variant="outline" disabled={pair.isPending}>
        {pair.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <MonitorCheck aria-hidden />}
        Pair screen
      </Button>
      <InlineError error={pair.error} title="The screen was not paired" className="basis-full" />
    </form>
  );
}

function ScreenRow({ screen }: { screen: DisplayScreen }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [confirming, setConfirming] = useState(false);
  const status = STATUS[screen.status];
  const revoke = useMutation({
    mutationFn: () => revokeDisplay(screen.id),
    onSuccess: () => {
      setConfirming(false);
      notify({ tone: "success", title: "Screen removed", description: `${screen.name} stops showing the queue within a minute.` });
      void queryClient.invalidateQueries({ queryKey: queryKeys.displays(screen.branch_id) });
    },
  });
  const copyAddress = async () => {
    try {
      await navigator.clipboard.writeText(`${window.location.origin}${screen.display_path}`);
      notify({ tone: "success", title: "Address copied", description: "Open it in the TV's browser." });
    } catch {
      notify({ tone: "error", title: "The address was not copied", description: `Type it on the TV: ${screen.display_path}` });
    }
  };
  return (
    <li className="space-y-3 py-4 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-1">
          <p className="font-semibold">{screen.name}</p>
          <p className="text-body-sm text-muted-foreground">
            {screen.rooms.length > 0 ? `Rooms ${screen.rooms.join(", ")}` : "Whole branch"}
            {screen.last_seen_at ? ` · Last seen ${formatRelative(screen.last_seen_at)}` : null}
          </p>
        </div>
        <Pill tone={status.tone} icon={status.icon}>
          {status.label}
        </Pill>
      </div>
      {screen.status === "pairing" ? (
        <div className="space-y-3">
          <p className="text-body-sm">
            On the TV, open <span className="tabular select-all break-all">{screen.display_path}</span> on this dashboard&apos;s address. It shows a
            6-digit code for 10 minutes.
          </p>
          <div className="flex flex-wrap items-end gap-3">
            <Button type="button" variant="ghost" size="sm" onClick={() => void copyAddress()}>
              <Copy aria-hidden />
              Copy address
            </Button>
          </div>
          <PairForm screen={screen} />
        </div>
      ) : null}
      {screen.status !== "revoked" ? (
        <Button type="button" variant="outline" size="sm" onClick={() => setConfirming(true)}>
          <MonitorOff aria-hidden />
          Remove screen
        </Button>
      ) : null}
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={`Remove ${screen.name}?`}
        description={<p>The TV stops showing the queue within a minute. To use it again, create a new screen and pair it.</p>}
        confirmLabel="Remove screen"
        destructive
        pending={revoke.isPending}
        error={revoke.error}
        onConfirm={() => revoke.mutate()}
      />
    </li>
  );
}

/** The Display screens section of a branch (frontend LLD 12.5), for branch admins with queue.displays.manage. */
export function DisplayScreens({ branchId }: { branchId: string }) {
  const screens = useQuery({ queryKey: queryKeys.displays(branchId), queryFn: ({ signal }) => listDisplays(branchId, signal) });
  return (
    <section aria-labelledby="display-screens" className="max-w-3xl space-y-5 rounded-xl border bg-card p-5">
      <div className="space-y-1">
        <h2 id="display-screens" className="text-title font-semibold">
          Waiting-hall screens
        </h2>
        <p className="text-body-sm text-muted-foreground">TVs that show token numbers and rooms as patients are called. They never show names.</p>
      </div>
      <NewScreenForm branchId={branchId} />
      {screens.isPending ? (
        <LoadingState label="Loading the screens" rows={2} />
      ) : screens.isError ? (
        <InlineError error={screens.error} title="The screens could not be loaded" />
      ) : screens.data.items.length === 0 ? (
        <EmptyState icon={Monitor} title="No screens yet" description="Create a screen, then open its address on the waiting-hall TV." />
      ) : (
        <ul className="divide-y" aria-label="Screens">
          {screens.data.items.map((screen) => (
            <ScreenRow key={screen.id} screen={screen} />
          ))}
        </ul>
      )}
    </section>
  );
}
