"use client";

import { isApiError } from "@slotsense/api-client/errors";
import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { cn } from "@slotsense/ui/utils";
import { useRouter } from "next/navigation";
import { useId, useState, type FormEvent } from "react";

import { patientApi } from "@/lib/browser-api";
import { problemText } from "@/lib/problem-text";

import { RIGHTS_KINDS, dueDate, rightsRequestSchema, type RightsKind } from "./rights";

interface RightsFormProps {
  locale: string;
  texts: Messages["patient"]["rights"];
  problems: Messages["problems"];
  /** The persons on the signed-in number other than the holder, by id. */
  persons: { id: string; name: string }[];
}

const FIELD = "h-12 w-full rounded-md border bg-background px-3";

/** A data rights request about the holder or a person on their number (E02-S04-AC1). */
export function RightsForm({ locale, texts, problems, persons }: RightsFormProps) {
  const router = useRouter();
  const ids = { kind: useId(), about: useId() };
  const [kind, setKind] = useState<RightsKind>("access");
  const [about, setAbout] = useState("");
  const [key, setKey] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ message: string; failed: boolean } | null>(null);

  async function send(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setSaid(null);
    try {
      const made = await patientApi.apiRequest("/rights-requests", rightsRequestSchema, {
        method: "POST",
        body: { kind, person_id: about || null },
        idempotencyKey: key,
      });
      setSaid({
        message: `${texts.sent} ${texts.reference}: ${made.reference}. ${texts.due}: ${dueDate(made.due_at, locale)}.`,
        failed: false,
      });
      setKey(crypto.randomUUID());
      router.refresh();
    } catch (error) {
      setSaid({ message: refusalText(error, texts, problems), failed: true });
      if (!isApiError(error)) throw error;
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={(event) => void send(event)} className="space-y-4" aria-labelledby={`${ids.kind}-title`}>
      <h2 id={`${ids.kind}-title`} className="text-title font-medium">
        {texts.ask}
      </h2>
      <div className="space-y-1">
        <label htmlFor={ids.kind} className="font-medium">
          {texts.kind}
        </label>
        <select id={ids.kind} className={FIELD} value={kind} onChange={(event) => setKind(event.target.value as RightsKind)}>
          {RIGHTS_KINDS.map((code) => (
            <option key={code} value={code}>
              {texts.kinds[code]}
            </option>
          ))}
        </select>
      </div>
      {persons.length > 0 && (
        <div className="space-y-1">
          <label htmlFor={ids.about} className="font-medium">
            {texts.about}
          </label>
          <select id={ids.about} className={FIELD} value={about} onChange={(event) => setAbout(event.target.value)}>
            <option value="">{texts.me}</option>
            {persons.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name}
              </option>
            ))}
          </select>
        </div>
      )}
      <button type="submit" disabled={busy} aria-busy={busy} className={cn(buttonVariants({ size: "lg" }), "min-h-12")}>
        {busy ? texts.sending : texts.send}
      </button>
      <p role={said?.failed ? "alert" : "status"} className="font-medium empty:hidden">
        {said?.message}
      </p>
    </form>
  );
}

/** A request about someone else's erasure or copy is refused unless the holder is them or a child's guardian (D-99). */
function refusalText(error: unknown, texts: RightsFormProps["texts"], problems: RightsFormProps["problems"]): string {
  if (!isApiError(error)) return problems.UNKNOWN;
  return error.details.reason === "not_the_data_principal" ? texts.notPrincipal : problemText(problems, error.code);
}
