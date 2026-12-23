"use client";

import { isApiError } from "@slotsense/api-client/errors";
import { localePath, type Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { CalendarCheck, LoaderCircle } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";

import { bookedSchema } from "@/features/booking/booking";
import { patientApi } from "@/lib/browser-api";
import { problemText } from "@/lib/problem-text";

interface ConfirmBookingProps {
  request: { person_id: string; doctor: string; branch_id: string; start: string };
  locale: Locale;
  texts: Messages["patient"]["book"];
  problems: Messages["problems"];
  timesHref: string;
}

const noSubscription = () => () => {};

type State = { kind: "ready" } | { kind: "busy" } | { kind: "booked"; reference: string } | { kind: "refused"; text: string };

/**
 * The one Confirm of a booking (E06-S03-AC3): nothing is booked before it. The Idempotency-Key is kept until the API
 * answers, so a retry after a lost answer returns the same booking instead of a second one.
 */
export function ConfirmBooking({ request, locale, texts, problems, timesHref }: ConfirmBookingProps) {
  const router = useRouter();
  const [state, setState] = useState<State>({ kind: "ready" });
  const key = useRef<string | null>(null);
  // Disabled until the page's script runs: a tap before that would otherwise do nothing and look like a booking.
  const interactive = useSyncExternalStore(noSubscription, () => true, () => false);

  useEffect(
    () => patientApi.setUnauthenticatedHandler(() => router.push(`${localePath(locale, "/login")}?next=%2Fbook`)),
    [locale, router],
  );

  async function confirm() {
    key.current ??= crypto.randomUUID();
    setState({ kind: "busy" });
    try {
      const booked = await patientApi.apiRequest("/appointments", bookedSchema, { method: "POST", idempotencyKey: key.current, body: request });
      setState({ kind: "booked", reference: booked.reference });
    } catch (error) {
      if (!isApiError(error)) {
        setState({ kind: "refused", text: problems.UNKNOWN });
        throw error;
      }
      key.current = null; // the API refused this booking: a new try is a new request
      setState({ kind: "refused", text: error.code === "LIMIT_REACHED" ? texts.limit : problemText(problems, error.code) });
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
  return (
    <div className="space-y-4">
      <button
        type="button"
        onClick={() => void confirm()}
        disabled={!interactive || state.kind === "busy"}
        className={cn(buttonVariants({ size: "lg" }), "h-auto min-h-12 whitespace-normal")}
      >
        {state.kind === "busy" && <LoaderCircle aria-hidden className="animate-spin" />}
        {state.kind === "busy" ? texts.booking : texts.confirm}
      </button>
      {state.kind === "refused" && (
        <div role="alert" className="space-y-2">
          <p className="font-medium text-destructive">{state.text}</p>
          <a href={timesHref} className="inline-flex min-h-11 items-center font-medium text-link underline underline-offset-4">
            {texts.otherTime}
          </a>
        </div>
      )}
    </div>
  );
}
