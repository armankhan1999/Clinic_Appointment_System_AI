"use client";

import { isApiError } from "@slotsense/api-client/errors";
import { localePath, type Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { CalendarCheck, LoaderCircle, Timer } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type MouseEvent } from "react";

import { bookedSchema, heldSchema, secondsLeft } from "@/features/booking/booking";
import { patientApi } from "@/lib/browser-api";
import { problemText } from "@/lib/problem-text";

interface ConfirmBookingProps {
  request: { person_id: string; doctor: string; branch_id: string; start: string };
  locale: Locale;
  texts: Messages["patient"]["book"];
  problems: Messages["problems"];
  timesHref: string;
}

interface Hold {
  id: string;
  expiresAt: number;
  /** Server clock minus this phone's clock, so the countdown follows the server's (LLD 7.4 POST /slot-holds). */
  skew: number;
}

type State =
  | { kind: "holding" }
  | { kind: "ready"; hold: Hold }
  | { kind: "busy"; hold: Hold }
  | { kind: "booked"; reference: string }
  | { kind: "lapsed" }
  | { kind: "refused"; text: string };

const noSubscription = () => () => {};
const HOLDS = "/slot-holds";

function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/**
 * The one Confirm of a booking (E06-S03-AC3), on a time held for this holder for 5 minutes (E03-S07): while the
 * holder checks the details nobody else can take it, and the countdown says how long is left. Nothing is booked
 * before the Confirm. Each Idempotency-Key is kept until the API answers, so a retry after a lost answer returns the
 * same hold or booking instead of a second one. Holding another time lets this one go on the server, and an unused
 * hold lapses by itself; "Choose another time" also releases it at once.
 */
export function ConfirmBooking({ request, locale, texts, problems, timesHref }: ConfirmBookingProps) {
  const router = useRouter();
  const [state, setState] = useState<State>({ kind: "holding" });
  const [now, setNow] = useState(() => Date.now());
  const holdKey = useRef<string | null>(null);
  const bookKey = useRef<string | null>(null);
  const started = useRef(false);
  // Disabled until the page's script runs: a tap before that would otherwise do nothing and look like a booking.
  const interactive = useSyncExternalStore(noSubscription, () => true, () => false);

  useEffect(
    () => patientApi.setUnauthenticatedHandler(() => router.push(`${localePath(locale, "/login")}?next=%2Fbook`)),
    [locale, router],
  );

  const refuse = useCallback(
    (error: unknown) => {
      if (!isApiError(error)) {
        setState({ kind: "refused", text: problems.UNKNOWN });
        throw error;
      }
      if (error.code === "HOLD_EXPIRED") setState({ kind: "lapsed" });
      else setState({ kind: "refused", text: error.code === "LIMIT_REACHED" ? texts.limit : problemText(problems, error.code) });
    },
    [problems, texts.limit],
  );

  const hold = useCallback(async () => {
    holdKey.current ??= crypto.randomUUID();
    setState({ kind: "holding" });
    const { doctor, branch_id, start } = request;
    try {
      const held = await patientApi.apiRequest(HOLDS, heldSchema, {
        method: "POST",
        idempotencyKey: holdKey.current,
        body: { doctor, branch_id, start },
      });
      holdKey.current = null; // the next hold of this time is a new request
      const received = Date.now();
      setNow(received);
      setState({ kind: "ready", hold: { id: held.hold_id, expiresAt: Date.parse(held.expires_at), skew: Date.parse(held.server_time) - received } });
    } catch (error) {
      if (isApiError(error)) holdKey.current = null;
      refuse(error);
    }
  }, [request, refuse]);

  useEffect(() => {
    if (started.current) return; // once per page, also under React's development double effects
    started.current = true;
    void hold();
  }, [hold]);

  const held = state.kind === "ready" ? state.hold : null;
  useEffect(() => {
    if (held === null) return;
    const tick = window.setInterval(() => {
      const at = Date.now();
      setNow(at);
      if (secondsLeft(held.expiresAt, at + held.skew) === 0) setState({ kind: "lapsed" });
    }, 1000);
    return () => window.clearInterval(tick);
  }, [held]);

  async function confirm(current: Hold) {
    bookKey.current ??= crypto.randomUUID();
    setState({ kind: "busy", hold: current });
    try {
      const booked = await patientApi.apiRequest("/appointments", bookedSchema, {
        method: "POST",
        idempotencyKey: bookKey.current,
        body: { ...request, hold_id: current.id },
      });
      setState({ kind: "booked", reference: booked.reference });
    } catch (error) {
      if (isApiError(error)) bookKey.current = null; // the API refused this booking: a new try is a new request
      refuse(error);
    }
  }

  async function chooseAnother(event: MouseEvent<HTMLAnchorElement>) {
    if (state.kind !== "ready") return; // no hold to let go: the link navigates as it is
    event.preventDefault();
    try {
      await patientApi.apiRequestNoContent(`${HOLDS}/${state.hold.id}`, { method: "DELETE" });
    } catch (error) {
      // A refused release changes nothing for the holder: the hold lapses by itself within 5 minutes.
      if (!isApiError(error)) throw error;
    } finally {
      router.push(timesHref);
    }
  }

  if (state.kind === "booked") {
    return (
      <section role="status" aria-labelledby="booked" className="space-y-2 rounded-lg border border-primary bg-primary-soft p-4">
        <h2 id="booked" className="flex items-center gap-2 text-title font-medium">
          <CalendarCheck aria-hidden className="size-6" />
          {texts.booked}
        </h2>
        <p>
          {texts.reference}: <span className="tabular font-medium">{state.reference}</span>
        </p>
      </section>
    );
  }

  const otherTime = (
    <a href={timesHref} onClick={(event) => void chooseAnother(event)} className="inline-flex min-h-11 items-center font-medium text-link underline underline-offset-4">
      {texts.otherTime}
    </a>
  );
  if (state.kind === "lapsed" || state.kind === "refused") {
    return (
      <div role="alert" className="space-y-3">
        <p className="font-medium text-destructive">{state.kind === "lapsed" ? problems.HOLD_EXPIRED : state.text}</p>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
          {state.kind === "lapsed" && (
            <button type="button" onClick={() => void hold()} className={cn(buttonVariants({ variant: "outline", size: "lg" }), "h-auto min-h-12 whitespace-normal")}>
              {texts.keepAgain}
            </button>
          )}
          {otherTime}
        </div>
      </div>
    );
  }

  const current = state.kind === "holding" ? null : state.hold;
  const left = current === null ? null : secondsLeft(current.expiresAt, now + current.skew);
  return (
    <div className="space-y-4">
      <p className="flex min-h-6 items-center gap-2 text-body-sm text-muted-foreground">
        {current === null ? (
          <>
            <LoaderCircle aria-hidden className="size-4 animate-spin" />
            <span role="status">{texts.keeping}</span>
          </>
        ) : (
          <>
            <Timer aria-hidden className="size-4" />
            <span>
              {texts.timeLeft}: <span className="tabular font-medium text-foreground">{clock(left ?? 0)}</span>
            </span>
          </>
        )}
      </p>
      <button
        type="button"
        onClick={() => current !== null && void confirm(current)}
        disabled={!interactive || current === null || state.kind === "busy"}
        className={cn(buttonVariants({ size: "lg" }), "h-auto min-h-12 whitespace-normal")}
      >
        {state.kind === "busy" && <LoaderCircle aria-hidden className="animate-spin" />}
        {state.kind === "busy" ? texts.booking : texts.confirm}
      </button>
      <div>{otherTime}</div>
    </div>
  );
}
