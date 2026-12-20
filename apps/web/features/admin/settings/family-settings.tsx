"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, LoaderCircle, RefreshCw, Save, TriangleAlert, Undo2 } from "lucide-react";
import { useMemo } from "react";
import { Controller, useForm } from "react-hook-form";
import { z } from "zod";

import { ErrorState, InlineError, LoadingState } from "@/components/states";
import { useToast } from "@/components/toaster";
import {
  RELATIONSHIPS,
  getFamilySettings,
  updateFamilySettings,
  type FamilySettings,
  type FamilySettingsChange,
  type Relationship,
} from "@/lib/api/family";
import { queryKeys } from "@/lib/query";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Field, FieldDescription, FieldError, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";
import { Switch } from "@slotsense/ui/switch";

/** The standard name of each fixed code; a hospital may relabel it in English and Hindi together. */
export const RELATIONSHIP_NAMES: Record<Relationship, string> = {
  self: "Self",
  spouse: "Spouse",
  child: "Child",
  parent: "Parent",
  sibling: "Sibling",
  grandparent: "Grandparent",
  other: "Other",
};

export const MAX_MEMBERS_CAP = 6;
const LABEL_MAX = 40;

const label = z.string().trim().max(LABEL_MAX, `At most ${LABEL_MAX} characters.`);

export const familySettingsFormSchema = z
  .object({
    max_members: z
      .number({ error: "Enter a number from 1 to 6." })
      .int("Enter a whole number.")
      .min(1, "Enter a number from 1 to 6.")
      .max(MAX_MEMBERS_CAP, "The limit is 6: ABDM allows six ABHA numbers per mobile number (ABDM-1124)."),
    relationships: z.array(z.object({ code: z.enum(RELATIONSHIPS), offered: z.boolean(), label_en: label, label_hi: label })),
  })
  .superRefine((value, ctx) => {
    value.relationships.forEach((row, index) => {
      if ((row.label_en === "") !== (row.label_hi === "")) {
        ctx.addIssue({
          code: "custom",
          path: ["relationships", index, row.label_en === "" ? "label_en" : "label_hi"],
          message: "A label needs both English and Hindi text, or neither.",
        });
      }
    });
    if (!value.relationships.some((row) => row.offered)) {
      ctx.addIssue({ code: "custom", path: ["relationships"], message: "Offer at least one relationship." });
    }
  });
export type FamilySettingsForm = z.infer<typeof familySettingsFormSchema>;

export function toFamilyForm(settings: FamilySettings): FamilySettingsForm {
  const byCode = new Map(settings.relationships.map((row) => [row.code, row]));
  return {
    max_members: settings.max_members,
    relationships: RELATIONSHIPS.map((code) => {
      const row = byCode.get(code);
      return { code, offered: row?.offered ?? true, label_en: row?.label_en ?? "", label_hi: row?.label_hi ?? "" };
    }),
  };
}

/** The whole policy is sent: the seven fixed codes in order, an empty label as null (the standard name). */
export function toFamilyChange(values: FamilySettingsForm): FamilySettingsChange {
  return {
    max_members: values.max_members,
    relationships: values.relationships.map((row) => ({
      code: row.code,
      offered: row.offered,
      label_en: row.label_en.trim() || null,
      label_hi: row.label_hi.trim() || null,
    })),
  };
}

/** The message for a refused save: 412 means someone else saved first (E06-S10-T03). */
export function familySaveProblem(error: unknown): string | null {
  if (!isApiError(error)) return null;
  if (error.status === 412 || error.code === "PRECONDITION_FAILED") {
    return "Someone else changed the family settings while you were editing. Reload to see their change, then make yours again.";
  }
  return null;
}

/** API pointers such as "/relationships/2/label_hi" as form paths. */
const API_FIELDS: Record<string, string> = { "/max_members": "max_members" };
for (const [index] of RELATIONSHIPS.entries()) {
  for (const key of ["label_en", "label_hi", "code"] as const) {
    API_FIELDS[`/relationships/${index}/${key}`] = `relationships.${index}.${key === "code" ? "offered" : key}`;
  }
}

export function FamilySettingsSection() {
  const settings = useQuery({
    queryKey: queryKeys.familySettings,
    queryFn: ({ signal }) => getFamilySettings(signal),
    refetchOnWindowFocus: false,
  });
  if (settings.isPending) return <LoadingState label="Loading family settings" rows={4} />;
  if (settings.isLoadingError) {
    return <ErrorState what="family settings" error={settings.error} onRetry={() => settings.refetch()} />;
  }
  return <FamilySettingsEditor key={settings.data.etag ?? "none"} settings={settings.data.data} etag={settings.data.etag} />;
}

function FamilySettingsEditor({ settings, etag }: { settings: FamilySettings; etag: string | null }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const original = useMemo(() => toFamilyForm(settings), [settings]);
  const form = useForm<FamilySettingsForm>({ resolver: zodResolver(familySettingsFormSchema), defaultValues: original });

  const save = useMutation({
    mutationFn: (values: FamilySettingsForm) => updateFamilySettings(toFamilyChange(values), etag ?? ""),
    onSuccess: (saved) => {
      queryClient.setQueryData(queryKeys.familySettings, saved);
      notify({ tone: "success", title: "Family settings saved" });
    },
    onError: (error) => {
      if (!isApiError(error)) return;
      for (const problem of error.fieldProblems) {
        const field = API_FIELDS[problem.pointer];
        if (field) form.setError(field as never, { type: "server", message: problem.message });
      }
    },
  });

  const errors = form.formState.errors;
  const stale = familySaveProblem(save.error);
  const overLimit = settings.accounts_over_limit;

  return (
    <form noValidate onSubmit={form.handleSubmit((values) => save.mutate(values))} className="space-y-4">
      <section aria-labelledby="family-settings-heading" className="rounded-xl border bg-card">
        <div className="space-y-1 border-b p-5">
          <h2 id="family-settings-heading" className="text-title font-medium">
            Family booking
          </h2>
          <p className="text-body-sm text-muted-foreground">
            Who one mobile number can book for. The relationship codes are the same for every hospital: you choose which to
            offer and may give them your own names in English and Hindi.
          </p>
        </div>

        <div className="grid gap-4 border-b p-5 sm:grid-cols-[16rem_1fr]">
          <Field data-invalid={!!errors.max_members}>
            <FieldLabel htmlFor="max_members">Members per mobile number</FieldLabel>
            <Input
              id="max_members"
              type="number"
              inputMode="numeric"
              min={1}
              max={MAX_MEMBERS_CAP}
              aria-invalid={!!errors.max_members}
              aria-describedby="max_members-help"
              {...form.register("max_members", { valueAsNumber: true })}
            />
            <FieldDescription id="max_members-help">1 to 6, as ABDM allows six ABHA numbers per mobile number.</FieldDescription>
            <FieldError errors={[errors.max_members]} />
          </Field>
          <div aria-live="polite" className="self-end">
            {overLimit > 0 ? (
              <p className="flex gap-2 rounded-lg border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3 text-body-sm text-status-attention">
                <TriangleAlert aria-hidden className="size-5 shrink-0" />
                {overLimit === 1 ? "1 mobile number holds" : `${overLimit} mobile numbers hold`} more members than this limit.
                Their members stay; nobody new can be added to them until they are under it.
              </p>
            ) : (
              <p className="flex gap-2 text-body-sm text-muted-foreground">
                <CircleCheck aria-hidden className="size-5 shrink-0" />
                No mobile number holds more members than this limit.
              </p>
            )}
          </div>
        </div>

        <fieldset className="p-5">
          <legend className="sr-only">Relationships offered</legend>
          <table className="w-full text-body-sm">
            <caption className="mb-3 text-left font-medium">Relationships</caption>
            <thead className="text-left text-muted-foreground">
              <tr>
                <th scope="col" className="py-2 pr-3 font-medium">
                  Code
                </th>
                <th scope="col" className="py-2 pr-3 font-medium">
                  Offered
                </th>
                <th scope="col" className="py-2 pr-3 font-medium">
                  Name in English
                </th>
                <th scope="col" className="py-2 font-medium">
                  Name in Hindi
                </th>
              </tr>
            </thead>
            <tbody>
              {original.relationships.map((row, index) => {
                const rowErrors = errors.relationships?.[index];
                const name = RELATIONSHIP_NAMES[row.code];
                return (
                  <tr key={row.code} className="border-t align-top">
                    <th scope="row" className="py-3 pr-3 font-medium">
                      {name}
                    </th>
                    <td className="py-3 pr-3">
                      <Controller
                        control={form.control}
                        name={`relationships.${index}.offered`}
                        render={({ field }) => (
                          <Switch
                            checked={field.value}
                            onCheckedChange={field.onChange}
                            aria-label={`Offer ${name}`}
                          />
                        )}
                      />
                    </td>
                    <td className="py-3 pr-3">
                      <Input
                        aria-label={`${name}: name in English`}
                        placeholder={name}
                        maxLength={LABEL_MAX}
                        aria-invalid={!!rowErrors?.label_en}
                        {...form.register(`relationships.${index}.label_en`)}
                      />
                      <FieldError errors={[rowErrors?.label_en]} />
                    </td>
                    <td className="py-3">
                      <Input
                        lang="hi"
                        aria-label={`${name}: name in Hindi`}
                        maxLength={LABEL_MAX}
                        aria-invalid={!!rowErrors?.label_hi}
                        {...form.register(`relationships.${index}.label_hi`)}
                      />
                      <FieldError errors={[rowErrors?.label_hi]} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <FieldError errors={[errors.relationships?.root ?? (errors.relationships as { message?: string } | undefined)]} />
          <p className="mt-3 text-body-sm text-muted-foreground">
            A code you stop offering is kept on the members who already have it; it is only left out when someone is added.
          </p>
        </fieldset>
      </section>

      <div className="space-y-3 rounded-xl border bg-card p-4">
        {stale ? (
          <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl border border-l-4 border-l-destructive p-3 text-sm">
            <p className="min-w-0 flex-1">{stale}</p>
            <Button type="button" variant="outline" onClick={() => queryClient.invalidateQueries({ queryKey: queryKeys.familySettings })}>
              <RefreshCw aria-hidden />
              Reload family settings
            </Button>
          </div>
        ) : (
          <InlineError error={save.error} title="The family settings were not saved" fieldsMarked={!!save.error && Object.keys(errors).length > 0} />
        )}
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" disabled={!form.formState.isDirty || save.isPending || etag === null}>
            {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
            Save family settings
          </Button>
          <Button
            type="button"
            variant="ghost"
            disabled={!form.formState.isDirty || save.isPending}
            onClick={() => {
              form.reset(original);
              save.reset();
            }}
          >
            <Undo2 aria-hidden />
            Discard changes
          </Button>
        </div>
      </div>
    </form>
  );
}
