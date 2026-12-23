"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Save } from "lucide-react";
import { useState, type FormEvent } from "react";

import { ErrorState, InlineError, LoadingState } from "@/components/states";
import { useToast } from "@/components/toaster";
import { getTenantSettings, updateVisibleProfileFields, visibleProfileFields, type TenantSettings } from "@/lib/api/tenant-settings";
import { can } from "@/lib/permissions";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";

const FIELD_LABEL: Record<string, string> = {
  photo: "Photo",
  qualifications: "Qualifications",
  specialty: "Specialty",
  department: "Department",
  languages: "Languages",
  consult_modes: "Consultation types",
  bio: "Bio",
  fee: "Consultation fee",
  hpr_id: "HPR ID",
  registration_council: "Medical council",
  registration_number: "Council registration number",
};

function FieldsForm({ settings, etag, editable }: { settings: TenantSettings; etag: string; editable: boolean }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [stale, setStale] = useState(false);
  const shown = new Set(visibleProfileFields(settings));
  const required = new Set(settings.required_profile_fields);
  const save = useMutation({
    mutationFn: (fields: string[]) => updateVisibleProfileFields(fields, etag),
    onSuccess: (saved) => {
      notify({ tone: "success", title: "Patient-facing fields saved", description: "Patient pages, WhatsApp cards and the assistant follow within a minute." });
      queryClient.setQueryData(queryKeys.tenantSettings, saved);
    },
    onError: (error) => setStale(isApiError(error) && error.status === 412),
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const chosen = new FormData(event.currentTarget).getAll("visible_fields").map(String);
    save.mutate(settings.profile_fields.filter((name) => chosen.includes(name) || required.has(name)));
  };
  return (
    <form onSubmit={submit} className="max-w-3xl space-y-4 rounded-xl border bg-card p-5" aria-labelledby="profile-fields-title">
      <div>
        <h2 id="profile-fields-title" className="text-base font-semibold">
          What patients see on doctor profiles
        </h2>
        <p className="text-body-sm text-muted-foreground">
          A field you clear is left out of patient pages, WhatsApp doctor cards and assistant answers. Staff screens still show it.
        </p>
      </div>
      <fieldset disabled={!editable || save.isPending}>
        <legend className="sr-only">Patient-facing profile fields</legend>
        <ul className="grid gap-2 sm:grid-cols-2">
          {settings.profile_fields.map((name) => (
            <li key={name}>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  name="visible_fields"
                  value={name}
                  defaultChecked={shown.has(name) || required.has(name)}
                  disabled={required.has(name)}
                  aria-describedby={required.has(name) ? "profile-fields-required" : undefined}
                  className="size-4 accent-primary"
                />
                {FIELD_LABEL[name] ?? name}
                {required.has(name) ? <span className="text-muted-foreground">(always shown)</span> : null}
              </label>
            </li>
          ))}
        </ul>
        <p id="profile-fields-required" className="mt-2 text-body-sm text-muted-foreground">
          The council and registration number are always shown: the doctor directory needs them.
        </p>
      </fieldset>
      {stale ? (
        <div role="alert" className="rounded-xl border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3 text-sm">
          <p className="font-semibold">Changed by someone else</p>
          <p>Someone saved the hospital settings meanwhile. Reload, then make your change again.</p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="mt-2"
            onClick={() => {
              setStale(false);
              save.reset();
              void queryClient.invalidateQueries({ queryKey: queryKeys.tenantSettings });
            }}
          >
            Reload
          </Button>
        </div>
      ) : (
        <InlineError error={save.error} title="The fields were not saved" />
      )}
      {editable ? (
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
          Save
        </Button>
      ) : (
        <p className="text-body-sm text-muted-foreground">Changing these needs the hospital settings permission.</p>
      )}
    </form>
  );
}

/** E09-S08-T03: which profile fields patients see, for the whole hospital. */
export function ProfileFieldsPanel() {
  const session = useSession();
  const reader = can(session.data, "settings.read");
  const settings = useQuery({ queryKey: queryKeys.tenantSettings, queryFn: ({ signal }) => getTenantSettings(signal), enabled: reader });
  if (!reader) return null;
  if (settings.isPending) return <LoadingState label="Loading the profile fields" rows={3} />;
  if (settings.isLoadingError) return <ErrorState what="the profile field settings" error={settings.error} onRetry={() => settings.refetch()} />;
  const { data, etag } = settings.data;
  return <FieldsForm key={etag ?? String(data.version)} settings={data} etag={etag ?? `"${data.version}"`} editable={can(session.data, "settings.write")} />;
}
