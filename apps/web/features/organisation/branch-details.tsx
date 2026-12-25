"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, LoaderCircle, Save } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { ErrorState, InlineError, LoadingState } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import { DisplayScreens } from "@/features/queue/display-screens";
import { getBranch, updateBranch, type BranchChange, type OrgBranch } from "@/lib/api/org";
import { can } from "@/lib/permissions";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Field, FieldDescription, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";

type Editable = "name" | "code" | "address" | "city" | "state_code" | "pincode" | "phone" | "timezone" | "hfr_id";

const FIELDS: { name: Editable; label: string; props?: React.ComponentProps<typeof Input>; optional?: boolean }[] = [
  { name: "name", label: "Name", props: { maxLength: 120 } },
  { name: "code", label: "Short code", props: { maxLength: 20, pattern: "[a-z0-9_]{2,20}" } },
  { name: "address", label: "Address", props: { maxLength: 500 } },
  { name: "city", label: "City", props: { maxLength: 80 } },
  { name: "state_code", label: "State code", props: { maxLength: 2, pattern: "[A-Z]{2}" } },
  { name: "pincode", label: "PIN code", props: { maxLength: 6, pattern: "[1-9][0-9]{5}", inputMode: "numeric" } },
  { name: "phone", label: "Phone", props: { maxLength: 30, type: "tel" } },
  { name: "timezone", label: "Time zone", props: { maxLength: 64, placeholder: "Asia/Kolkata" }, optional: true },
  { name: "hfr_id", label: "HFR facility ID", props: { maxLength: 64 }, optional: true },
];

/** The 422 field errors keyed by field name, from RFC 9457 `errors[].pointer` such as `/body/pincode`. */
function fieldErrors(error: unknown): Partial<Record<Editable, string>> {
  if (!isApiError(error) || error.status !== 422) return {};
  const marked: Partial<Record<Editable, string>> = {};
  for (const problem of error.fieldProblems) {
    const name = FIELDS.find((field) => field.name === problem.pointer.split("/").pop())?.name;
    if (name) marked[name] = problem.message;
  }
  return marked;
}

function BranchForm({ branch, etag, editable }: { branch: OrgBranch; etag: string; editable: boolean }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [stale, setStale] = useState(false);
  const save = useMutation({
    mutationFn: (change: BranchChange) => updateBranch(branch.id, change, etag),
    onSuccess: async (saved) => {
      notify({ tone: "success", title: "Branch saved", description: saved.data.name });
      queryClient.setQueryData(queryKeys.orgBranch(branch.id), saved);
      await queryClient.invalidateQueries({ queryKey: queryKeys.orgBranches });
    },
    onError: (error) => setStale(isApiError(error) && error.status === 412),
  });
  const marked = fieldErrors(save.error);
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const change: BranchChange = {};
    for (const field of FIELDS) {
      const value = String(data.get(field.name) ?? "").trim();
      if (value !== (branch[field.name] ?? "") && (value || !field.optional)) change[field.name] = value;
    }
    if (Object.keys(change).length > 0) save.mutate(change);
  };
  return (
    <form onSubmit={submit} className="max-w-3xl space-y-4 rounded-xl border bg-card p-5">
      <fieldset disabled={!editable || save.isPending} className="grid gap-4 sm:grid-cols-2">
        <legend className="sr-only">Branch details</legend>
        {FIELDS.map((field) => (
          <Field key={field.name} data-invalid={marked[field.name] ? true : undefined}>
            <FieldLabel htmlFor={`branch-${field.name}`}>
              {field.label}
              {field.optional ? <span className="text-muted-foreground"> (optional)</span> : null}
            </FieldLabel>
            <Input
              id={`branch-${field.name}`}
              name={field.name}
              defaultValue={branch[field.name] ?? ""}
              required={!field.optional}
              aria-invalid={marked[field.name] ? true : undefined}
              aria-describedby={marked[field.name] ? `branch-${field.name}-error` : undefined}
              {...field.props}
            />
            {marked[field.name] ? (
              <FieldDescription id={`branch-${field.name}-error`} className="text-destructive">
                {marked[field.name]}
              </FieldDescription>
            ) : null}
          </Field>
        ))}
      </fieldset>
      {stale ? (
        <div role="alert" className="rounded-xl border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3 text-sm">
          <p className="font-semibold">Changed by someone else</p>
          <p>Someone saved this branch while you were editing. Reload to see their version, then make your change again.</p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="mt-2"
            onClick={() => {
              setStale(false);
              save.reset();
              void queryClient.invalidateQueries({ queryKey: queryKeys.orgBranch(branch.id) });
            }}
          >
            Reload
          </Button>
        </div>
      ) : (
        <InlineError error={save.error} title="The branch was not saved" fieldsMarked={Object.keys(marked).length > 0} />
      )}
      {editable ? (
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
          Save changes
        </Button>
      ) : (
        <p className="text-body-sm text-muted-foreground">You can view this branch. Changing it needs the branch manager role.</p>
      )}
    </form>
  );
}

/** One branch's details (E01-S01-AC2, AC3): another tenant's or an unreachable branch answers 404. */
export function BranchDetails({ branchId }: { branchId: string }) {
  const session = useSession();
  const branch = useQuery({ queryKey: queryKeys.orgBranch(branchId), queryFn: ({ signal }) => getBranch(branchId, signal) });
  const back = (
    <Button asChild variant="outline">
      <Link href="/settings/organisation">
        <ArrowLeft aria-hidden />
        All branches
      </Link>
    </Button>
  );
  if (branch.isPending) return <LoadingState label="Loading the branch" rows={5} />;
  if (branch.isLoadingError) {
    const missing = isApiError(branch.error) && branch.error.status === 404;
    return (
      <div className="space-y-4">
        {back}
        <ErrorState what={missing ? "this branch: it does not exist or is outside your branches" : "the branch"} error={branch.error} onRetry={missing ? undefined : () => branch.refetch()} />
      </div>
    );
  }
  const { data, etag } = branch.data;
  return (
    <div className="space-y-4">
      <PageHeader
        title={data.name}
        description={
          <span className="inline-flex items-center gap-2">
            <Pill tone={data.status === "active" ? "booked" : "neutral"}>{data.status === "active" ? "Active" : data.status === "setup" ? "In setup" : "Inactive"}</Pill>
            {data.code}
          </span>
        }
        actions={back}
      />
      <BranchForm key={etag ?? String(data.version)} branch={data} etag={etag ?? `"${data.version}"`} editable={can(session.data, "branches.manage")} />
      {can(session.data, "queue.displays.manage") ? <DisplayScreens branchId={data.id} /> : null}
    </div>
  );
}
