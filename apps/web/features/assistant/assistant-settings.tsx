"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleX, LoaderCircle, Save, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useId, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import {
  getAssistantSettings,
  updateAssistantSettings,
  type AssistantSettings,
  type AssistantSettingsPatch,
  type Weekday,
} from "@/lib/api/assistant";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Checkbox } from "@slotsense/ui/checkbox";
import { Input } from "@slotsense/ui/input";
import { Switch } from "@slotsense/ui/switch";

import { assistantKeys } from "./keys";

const LANGUAGES: { code: string; name: string; regional: boolean }[] = [
  { code: "en", name: "English", regional: false },
  { code: "hi", name: "Hindi", regional: false },
  { code: "mr", name: "Marathi", regional: true },
  { code: "ta", name: "Tamil", regional: true },
  { code: "te", name: "Telugu", regional: true },
  { code: "bn", name: "Bengali", regional: true },
  { code: "kn", name: "Kannada", regional: true },
  { code: "gu", name: "Gujarati", regional: true },
];

const DAYS: { code: Weekday; name: string }[] = [
  { code: "mon", name: "Monday" },
  { code: "tue", name: "Tuesday" },
  { code: "wed", name: "Wednesday" },
  { code: "thu", name: "Thursday" },
  { code: "fri", name: "Friday" },
  { code: "sat", name: "Saturday" },
  { code: "sun", name: "Sunday" },
];

type Form = { enabled: boolean; languages: string[]; days: Weekday[]; start: string; end: string };

const formOf = (s: AssistantSettings): Form => ({
  enabled: s.enabled,
  languages: s.languages,
  days: s.handoff_hours.days,
  start: s.handoff_hours.start,
  end: s.handoff_hours.end,
});

function changesOf(form: Form, original: AssistantSettings): AssistantSettingsPatch {
  const patch: AssistantSettingsPatch = {};
  const before = formOf(original);
  if (form.enabled !== before.enabled) patch.enabled = form.enabled;
  if ([...form.languages].sort().join() !== [...before.languages].sort().join()) patch.languages = form.languages;
  const hoursChanged =
    form.start !== before.start || form.end !== before.end || [...form.days].sort().join() !== [...before.days].sort().join();
  if (hoursChanged)
    patch.handoff_hours = { time_zone: original.handoff_hours.time_zone, days: form.days, start: form.start, end: form.end };
  return patch;
}

const toggle = <T,>(list: T[], value: T, on: boolean): T[] =>
  on ? [...new Set([...list, value])] : list.filter((each) => each !== value);

export function AssistantSettingsPage() {
  const query = useQuery({ queryKey: assistantKeys.settings, queryFn: ({ signal }) => getAssistantSettings(signal) });
  return (
    <>
      <PageHeader
        title="Assistant settings"
        description="What the AI assistant does for your patients on WhatsApp, Telegram and the web chat."
      />
      <RefetchNotice query={query} what="the assistant settings" />
      {query.isPending ? (
        <LoadingState label="Loading the assistant settings" rows={3} />
      ) : query.isLoadingError ? (
        <ErrorState what="the assistant settings" error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        // A new version (saved here or elsewhere) starts the form again from what the server holds.
        <SettingsForm
          key={query.data.data.version}
          settings={query.data.data}
          etag={query.data.etag ?? `"${query.data.data.version}"`}
        />
      )}
    </>
  );
}

function SettingsForm({ settings, etag }: { settings: AssistantSettings; etag: string }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const ids = useId();
  const [form, setForm] = useState<Form>(() => formOf(settings));
  const [hoursError, setHoursError] = useState<string | null>(null);

  const save = useMutation({
    mutationFn: (patch: AssistantSettingsPatch) => updateAssistantSettings(patch, etag),
    onSuccess: ({ data }) => {
      queryClient.setQueryData(assistantKeys.settings, { data, etag: `"${data.version}"` });
      notify({ tone: "success", title: "Assistant settings saved", description: "They apply to the next patient message." });
    },
    onError: (error) => {
      if (isApiError(error) && error.code === "PRECONDITION_FAILED") void queryClient.invalidateQueries({ queryKey: assistantKeys.settings });
    },
  });

  const noNumber = settings.emergency_number.trim() === "";
  const patch = changesOf(form, settings);
  const dirty = Object.keys(patch).length > 0;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (form.days.length === 0) return setHoursError("Choose at least one day when staff answer chats.");
    if (form.start >= form.end) return setHoursError("The end time must be after the start time.");
    if (form.languages.length === 0) return setHoursError("Keep at least one language.");
    setHoursError(null);
    save.mutate(patch);
  }

  return (
    <form onSubmit={submit} className="space-y-6" aria-describedby={hoursError ? `${ids}-error` : undefined}>
      <section aria-labelledby={`${ids}-switch`} className="space-y-3 rounded-xl border bg-card p-4">
        <h2 id={`${ids}-switch`} className="text-title font-semibold">
          Assistant replies
        </h2>
        <div className="flex items-center gap-3">
          <Switch
            id={`${ids}-enabled`}
            checked={form.enabled}
            disabled={noNumber && !form.enabled}
            aria-describedby={`${ids}-enabled-hint`}
            onCheckedChange={(on) => setForm((f) => ({ ...f, enabled: on }))}
          />
          <label htmlFor={`${ids}-enabled`} className="font-medium">
            The assistant answers patients
          </label>
        </div>
        <p id={`${ids}-enabled-hint`} className="flex items-center gap-1.5 text-sm">
          {form.enabled ? (
            <>
              <CircleCheck aria-hidden className="size-4 text-status-completed" /> On: patients get answers and booking help
              from the assistant.
            </>
          ) : (
            <>
              <CircleX aria-hidden className="size-4 text-muted-foreground" /> Off: patients get buttons for booking and a
              &apos;Talk to staff&apos; option.
            </>
          )}
        </p>
        <div className="rounded-lg bg-muted/50 p-3 text-sm">
          <p>
            <span className="font-medium">Emergency number: </span>
            {noNumber ? (
              <span className="inline-flex items-center gap-1 font-medium text-destructive">
                <TriangleAlert aria-hidden className="size-4" /> Not set. Set it before you switch the assistant on.
              </span>
            ) : (
              settings.emergency_number
            )}
          </p>
          <p>
            <span className="font-medium">Emergency phrases: </span>
            {settings.emergency_phrase_count}
          </p>
          <p className="mt-1 text-muted-foreground">
            Change the number and phrases in{" "}
            <Link href="/admin/settings" className="underline underline-offset-2">
              Clinic settings
            </Link>
            ; a branch&apos;s own casualty number is set on the branch. Changes apply to the next message.
          </p>
        </div>
      </section>

      <fieldset className="space-y-3 rounded-xl border bg-card p-4">
        <legend className="px-1 text-title font-semibold">Languages</legend>
        <p className="text-sm text-muted-foreground">
          The assistant replies in the patient&apos;s language when it is on this list. Regional languages need them in
          your plan.
        </p>
        <ul className="grid grid-cols-2 gap-3 md:grid-cols-4">
          {LANGUAGES.map((language) => (
            <li key={language.code} className="flex items-center gap-2">
              <Checkbox
                id={`${ids}-lang-${language.code}`}
                checked={form.languages.includes(language.code)}
                onCheckedChange={(on) => setForm((f) => ({ ...f, languages: toggle(f.languages, language.code, on === true) }))}
              />
              <label htmlFor={`${ids}-lang-${language.code}`}>
                {language.name}
                {language.regional ? <span className="text-muted-foreground"> (regional)</span> : null}
              </label>
            </li>
          ))}
        </ul>
      </fieldset>

      <fieldset className="space-y-3 rounded-xl border bg-card p-4">
        <legend className="px-1 text-title font-semibold">Staff hours for chats</legend>
        <p className="text-sm text-muted-foreground">
          When a patient asks for staff outside these hours, the assistant says when someone will reply. Time zone:{" "}
          {settings.handoff_hours.time_zone}.
        </p>
        <ul className="grid grid-cols-2 gap-3 md:grid-cols-4" aria-label="Days">
          {DAYS.map((day) => (
            <li key={day.code} className="flex items-center gap-2">
              <Checkbox
                id={`${ids}-day-${day.code}`}
                checked={form.days.includes(day.code)}
                onCheckedChange={(on) => setForm((f) => ({ ...f, days: toggle(f.days, day.code, on === true) }))}
              />
              <label htmlFor={`${ids}-day-${day.code}`}>{day.name}</label>
            </li>
          ))}
        </ul>
        <div className="flex flex-wrap gap-4">
          <div className="space-y-1.5">
            <label htmlFor={`${ids}-start`} className="font-medium">
              From
            </label>
            <Input id={`${ids}-start`} type="time" value={form.start} onChange={(e) => setForm((f) => ({ ...f, start: e.target.value }))} />
          </div>
          <div className="space-y-1.5">
            <label htmlFor={`${ids}-end`} className="font-medium">
              To
            </label>
            <Input id={`${ids}-end`} type="time" value={form.end} onChange={(e) => setForm((f) => ({ ...f, end: e.target.value }))} />
          </div>
        </div>
      </fieldset>

      {hoursError ? (
        <p id={`${ids}-error`} role="alert" className="text-sm text-destructive">
          {hoursError}
        </p>
      ) : null}
      <InlineError title="The settings were not saved" error={save.error} />
      <div className="flex gap-3">
        <Button type="submit" disabled={!dirty || save.isPending}>
          {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
          Save changes
        </Button>
        <Button type="button" variant="outline" disabled={!dirty || save.isPending} onClick={() => setForm(formOf(settings))}>
          Undo changes
        </Button>
      </div>
    </form>
  );
}
