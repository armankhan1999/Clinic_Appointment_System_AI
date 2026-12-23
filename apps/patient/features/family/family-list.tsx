"use client";

import { isApiError } from "@slotsense/api-client/errors";
import { localePath, type Locale } from "@slotsense/i18n/locales";
import type { Messages } from "@slotsense/i18n/messages";
import { buttonVariants } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { cn } from "@slotsense/ui/utils";
import { Clock } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";

import { correctionOf, editMember, refusalText, removeMember, type Correction } from "@/features/family/api";
import type { Member } from "@/features/family/family";
import { patientApi } from "@/lib/browser-api";
import { languageOf } from "@/lib/text";

const SEXES = ["female", "male", "other", "undisclosed"] as const;
const NAME_MAX = 100; // clinic/patients/domain/family.py NAME_MAX; the API checks it again

type FamilyTexts = Messages["patient"]["family"];

interface Texts {
  texts: FamilyTexts;
  problems: Messages["problems"];
}

interface FamilyListProps extends Texts {
  locale: Locale;
  members: Member[];
  /** Each member's relationship and date of birth as read in this language, by person id. */
  labels: Record<string, { relationship: string; born: string | null }>;
  today: string;
}

/** The persons on this number, each with a correction and a removal (E06-S08; frontend LLD 12.3 /family). */
export function FamilyList({ locale, texts, problems, members, labels, today }: FamilyListProps) {
  const router = useRouter();
  const [open, setOpen] = useState<{
    personId: string;
    action: "edit" | "remove";
  } | null>(null);
  const [done, setDone] = useState<string | null>(null);

  useEffect(
    () => patientApi.setUnauthenticatedHandler(() => router.push(`${localePath(locale, "/login")}?next=%2Ffamily`)),
    [locale, router],
  );

  if (members.length === 0) return <p className="rounded-lg border bg-card p-4">{texts.empty}</p>;
  const finish = (message: string) => {
    setOpen(null);
    setDone(message);
    router.refresh();
  };
  return (
    <div className="space-y-3">
      <ul className="divide-y rounded-lg border bg-card">
        {members.map((member) => {
          const editing = open?.personId === member.person_id && open.action === "edit";
          const removing = open?.personId === member.person_id && open.action === "remove";
          return (
            <li key={member.person_id} className="space-y-3 px-4 py-3">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1">
                  <p className="font-medium" lang={languageOf(member.full_name)}>
                    {member.full_name}
                  </p>
                  <p className="text-body-sm text-muted-foreground">
                    {labels[member.person_id]?.relationship}
                    {labels[member.person_id]?.born && (
                      <>
                        {" · "}
                        {texts.born} <span className="tabular">{labels[member.person_id]?.born}</span>
                      </>
                    )}
                  </p>
                  {member.is_guardian && <p className="text-body-sm">{texts.guardian}</p>}
                  {member.date_of_birth_waiting && (
                    <p className="flex items-center gap-1.5 text-body-sm font-medium">
                      <Clock aria-hidden className="size-4" />
                      {texts.birthDateWaiting}
                    </p>
                  )}
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    aria-expanded={editing}
                    onClick={() => setOpen(editing ? null : { personId: member.person_id, action: "edit" })}
                    className={cn(buttonVariants({ variant: "outline" }), "min-h-11")}
                  >
                    {texts.change}
                  </button>
                  {member.relationship !== "self" && (
                    <button
                      type="button"
                      aria-expanded={removing}
                      onClick={() => setOpen(removing ? null : { personId: member.person_id, action: "remove" })}
                      className={cn(buttonVariants({ variant: "ghost" }), "min-h-11")}
                    >
                      {texts.remove}
                    </button>
                  )}
                </div>
              </div>
              {editing && (
                <EditMember
                  member={member}
                  locale={locale}
                  texts={texts}
                  problems={problems}
                  today={today}
                  onClose={() => setOpen(null)}
                  onDone={finish}
                />
              )}
              {removing && (
                <RemoveMember
                  member={member}
                  locale={locale}
                  texts={texts}
                  problems={problems}
                  onClose={() => setOpen(null)}
                  onDone={finish}
                />
              )}
            </li>
          );
        })}
      </ul>
      <p role="status" className="font-medium empty:hidden">
        {done}
      </p>
    </div>
  );
}

interface ActionProps extends Texts {
  member: Member;
  locale: Locale;
  onClose: () => void;
  onDone: (message: string) => void;
}

function RemoveMember({ member, locale, texts, problems, onClose, onDone }: ActionProps) {
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const keep = useRef<HTMLButtonElement>(null);
  const id = useId();
  useEffect(() => keep.current?.focus(), []);

  async function remove() {
    setBusy(true);
    setProblem(null);
    try {
      await removeMember(member.link_id);
      onDone(`${texts.removed} ${member.full_name}`);
    } catch (error) {
      setProblem(refusalText(error, member, texts, problems, locale));
      if (!isApiError(error)) throw error;
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby={`${id}-question`} className="space-y-3 rounded-lg border bg-muted/40 p-4">
      <p id={`${id}-question`} className="font-medium">
        <span lang={languageOf(member.full_name)}>{member.full_name}</span>: {texts.removeQuestion}
      </p>
      {problem && (
        <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 font-medium">
          {problem}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => void remove()}
          disabled={busy}
          aria-busy={busy}
          className={cn(buttonVariants({ variant: "destructive" }), "min-h-11")}
        >
          {texts.remove}
        </button>
        <button ref={keep} type="button" onClick={onClose} className={cn(buttonVariants({ variant: "outline" }), "min-h-11")}>
          {texts.keep}
        </button>
      </div>
    </section>
  );
}

function EditMember({ member, locale, texts, problems, today, onClose, onDone }: ActionProps & { today: string }) {
  const [draft, setDraft] = useState({
    full_name: member.full_name,
    date_of_birth: member.date_of_birth ?? "",
    sex: member.sex ?? "",
  });
  const [sent, setSent] = useState<{
    challenge_id: string;
    last4: string;
    correction: Correction;
  } | null>(null);
  const [code, setCode] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // One key per save: a retried tap is replayed by the API, never applied twice.
  const key = useRef<string | null>(null);
  const first = useRef<HTMLInputElement>(null);
  const codeInput = useRef<HTMLInputElement>(null);
  const id = useId();
  useEffect(() => first.current?.focus(), []);
  useEffect(() => {
    if (sent) codeInput.current?.focus();
  }, [sent]);

  const set = (name: keyof typeof draft, value: string) => {
    key.current = null;
    setSent(null);
    setDraft((current) => ({ ...current, [name]: value }));
  };

  async function save() {
    setProblem(null);
    const correction = sent?.correction ?? correctionOf(member, draft);
    if (Object.keys(correction).length === 0) {
      setProblem(texts.problems.no_change);
      return;
    }
    const name = correction.full_name;
    if (name !== undefined && (name.length < 2 || name.length > NAME_MAX || /\d/.test(name))) {
      setProblem(texts.problems.invalid_name);
      return;
    }
    if (correction.date_of_birth !== undefined && correction.date_of_birth > today) {
      setProblem(texts.problems.in_future);
      return;
    }
    if (sent && !/^\d{6}$/.test(code)) {
      setProblem(problems.OTP_INVALID);
      return;
    }
    key.current ??= crypto.randomUUID();
    setBusy(true);
    try {
      const edited = await editMember(
        member.person_id,
        correction,
        key.current,
        sent ? { challenge_id: sent.challenge_id, code } : undefined,
      );
      key.current = null;
      if (edited.code_sent) {
        setSent({
          challenge_id: edited.code_sent.challenge_id,
          last4: edited.code_sent.destination_last4,
          correction,
        });
        setCode("");
        return;
      }
      onDone(edited.review ? `${texts.saved} ${texts.birthDateSent}` : texts.saved);
    } catch (error) {
      setProblem(refusalText(error, member, texts, problems, locale));
      // A wrong code keeps the code step; an expired or locked one needs a new code, so the next save asks again.
      if (isApiError(error) && (error.code === "OTP_EXPIRED" || error.code === "OTP_LOCKED")) {
        key.current = null;
        setSent(null);
      }
      if (!isApiError(error)) throw error;
    } finally {
      setBusy(false);
    }
  }

  const label = "block font-medium";
  return (
    <form
      noValidate
      aria-labelledby={`${id}-title`}
      className="space-y-4 rounded-lg border bg-muted/40 p-4"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <h3 id={`${id}-title`} className="font-medium">
        {texts.change}: <span lang={languageOf(member.full_name)}>{member.full_name}</span>
      </h3>
      <div className="space-y-2">
        <label htmlFor={`${id}-name`} className={label}>
          {texts.fullName}
        </label>
        <Input
          ref={first}
          id={`${id}-name`}
          autoComplete="off"
          maxLength={NAME_MAX * 2}
          value={draft.full_name}
          onChange={(event) => set("full_name", event.target.value)}
          className="h-12 max-w-sm"
        />
      </div>
      <div className="space-y-2">
        <label htmlFor={`${id}-born`} className={label}>
          {texts.dateOfBirth}
        </label>
        <Input
          id={`${id}-born`}
          type="date"
          max={today}
          value={draft.date_of_birth}
          onChange={(event) => set("date_of_birth", event.target.value)}
          className="h-12 max-w-56"
        />
      </div>
      <fieldset className="space-y-2">
        <legend className={label}>{texts.sex}</legend>
        <div className="flex flex-wrap gap-x-5">
          {SEXES.map((sex) => (
            <label key={sex} className="flex min-h-11 items-center gap-2">
              <input
                type="radio"
                name={`${id}-sex`}
                value={sex}
                checked={draft.sex === sex}
                onChange={() => set("sex", sex)}
                className="size-5 accent-primary"
              />
              {texts.sexes[sex]}
            </label>
          ))}
        </div>
      </fieldset>
      {sent && (
        <div className="space-y-2">
          <label htmlFor={`${id}-code`} className={label}>
            {texts.code}
          </label>
          <p id={`${id}-code-hint`} className="text-body-sm text-muted-foreground">
            {texts.codeSent} <span className="tabular font-medium text-foreground">{sent.last4}</span>
          </p>
          <Input
            ref={codeInput}
            id={`${id}-code`}
            name="code"
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            pattern="[0-9]*"
            maxLength={6}
            value={code}
            onChange={(event) => setCode(event.target.value.replace(/\D/g, ""))}
            aria-describedby={`${id}-code-hint`}
            className="h-12 max-w-40 text-center text-lg tracking-[0.3em] tabular"
          />
        </div>
      )}
      {problem && (
        <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/5 px-4 py-3 font-medium">
          {problem}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} aria-busy={busy} className={cn(buttonVariants(), "min-h-11")}>
          {sent ? texts.confirmCode : texts.saveChanges}
        </button>
        <button type="button" onClick={onClose} className={cn(buttonVariants({ variant: "outline" }), "min-h-11")}>
          {texts.cancel}
        </button>
      </div>
    </form>
  );
}
