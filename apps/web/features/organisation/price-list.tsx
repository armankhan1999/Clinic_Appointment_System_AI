"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { IndianRupee, LoaderCircle, Plus } from "lucide-react";
import { useState, type FormEvent } from "react";

import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { FEATURES, hasFeature } from "@/lib/entitlements";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import { getDoctors } from "@/lib/api/endpoints";
import {
  RUPEE_INPUT_PATTERN,
  VISIT_TYPES,
  VISIT_TYPE_NAMES,
  changeFeeItem,
  createFeeItem,
  formatPaise,
  getDepartments,
  getFeeItems,
  type FeeItem,
  type VisitType,
} from "@/lib/api/org";
import type { Session } from "@/lib/api/schemas";
import { useClinicToday } from "@/lib/clinic-today";
import { formatLongDate, formatRelative } from "@/lib/dates";
import { can } from "@/lib/permissions";
import { queryKeys } from "@/lib/query";
import { Button } from "@slotsense/ui/button";
import { Field, FieldDescription, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@slotsense/ui/select";

const ANY = "any";

type Names = { branch: (id: string | null) => string; department: (id: string | null) => string | null; doctor: (id: string | null) => string | null };

/** What a row applies to, most specific first: the doctor, else the department, else every visit of that type. */
function appliesTo(item: FeeItem, names: Names): string {
  return names.doctor(item.doctor_id) ?? names.department(item.department_id) ?? "Every doctor";
}

function ChangeFee({ item, onDone }: { item: FeeItem; onDone: () => void }) {
  const queryClient = useQueryClient();
  const today = useClinicToday();
  const notify = useToast();
  const change = useMutation({
    mutationFn: (input: { fee: string; effective_from: string }) => changeFeeItem(item, input),
    onSuccess: async ({ item: saved }) => {
      notify({ tone: "success", title: "Fee changed", description: `${formatPaise(saved.fee_paise)} from ${formatLongDate(saved.effective_from)}` });
      onDone();
      await queryClient.invalidateQueries({ queryKey: queryKeys.feeItems });
    },
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    change.mutate({ fee: String(data.get("fee") ?? "").trim(), effective_from: String(data.get("from") ?? "") });
  };
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
      <Field className="w-32">
        <FieldLabel htmlFor={`fee-${item.id}`}>New fee (₹)</FieldLabel>
        <Input id={`fee-${item.id}`} name="fee" inputMode="decimal" pattern={RUPEE_INPUT_PATTERN} required defaultValue={(item.fee_paise / 100).toFixed(2)} />
      </Field>
      <Field className="w-40">
        <FieldLabel htmlFor={`from-${item.id}`}>From</FieldLabel>
        <Input id={`from-${item.id}`} name="from" type="date" min={today} required defaultValue={today} />
      </Field>
      <Button type="submit" size="sm" disabled={change.isPending}>
        Save
      </Button>
      <Button type="button" size="sm" variant="ghost" onClick={onDone}>
        Cancel
      </Button>
      <InlineError error={change.error} title="The fee was not changed" className="basis-full" />
    </form>
  );
}

function AddFee({ session, doctors, departments }: { session: Session; doctors: { id: string; name: string }[]; departments: { id: string; name: string }[] }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const today = useClinicToday();
  const [key, setKey] = useState(() => crypto.randomUUID());
  const [visitType, setVisitType] = useState<VisitType>("new");
  const [branch, setBranch] = useState(ANY);
  const [department, setDepartment] = useState(ANY);
  const [doctor, setDoctor] = useState(ANY);
  const create = useMutation({
    mutationFn: (input: Parameters<typeof createFeeItem>[0]) => createFeeItem(input, key),
    onSuccess: async (item) => {
      notify({ tone: "success", title: "Fee added", description: `${VISIT_TYPE_NAMES[item.visit_type]}: ${formatPaise(item.fee_paise)}` });
      setKey(crypto.randomUUID());
      await queryClient.invalidateQueries({ queryKey: queryKeys.feeItems });
    },
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    create.mutate({
      visit_type: visitType,
      fee: String(data.get("fee") ?? "").trim(),
      effective_from: String(data.get("from") ?? ""),
      branch_id: branch === ANY ? null : branch,
      department_id: department === ANY ? null : department,
      doctor_id: doctor === ANY ? null : doctor,
      follow_up_window_days: visitType === "follow_up" && data.get("window") ? Number(data.get("window")) : null,
    });
  };
  const choice = (id: string, label: string, value: string, onChange: (value: string) => void, options: { id: string; name: string }[], anyLabel: string) => (
    <Field>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id} className="w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ANY}>{anyLabel}</SelectItem>
          {options.map((option) => (
            <SelectItem key={option.id} value={option.id}>
              {option.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  );
  return (
    <section aria-labelledby="add-fee" className="space-y-3 rounded-xl border bg-card p-5">
      <h3 id="add-fee" className="font-semibold">
        Add a fee
      </h3>
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <Field>
          <FieldLabel htmlFor="fee-visit">Visit type</FieldLabel>
          <Select value={visitType} onValueChange={(value) => setVisitType(value as VisitType)}>
            <SelectTrigger id="fee-visit" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {VISIT_TYPES.map((type) => (
                <SelectItem key={type} value={type}>
                  {VISIT_TYPE_NAMES[type]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        {choice("fee-branch", "Branch", branch, setBranch, session.branches, "Every branch (hospital price)")}
        {departments.length > 0 ? choice("fee-department", "Department", department, setDepartment, departments, "Every department") : null}
        {choice("fee-doctor", "Doctor", doctor, setDoctor, doctors, "Every doctor")}
        <Field>
          <FieldLabel htmlFor="fee-amount">Fee (₹)</FieldLabel>
          <Input id="fee-amount" name="fee" inputMode="decimal" pattern={RUPEE_INPUT_PATTERN} required placeholder="500" />
          <FieldDescription>Rupees, up to two decimals.</FieldDescription>
        </Field>
        <Field>
          <FieldLabel htmlFor="fee-from">Effective from</FieldLabel>
          <Input id="fee-from" name="from" type="date" min={today} required defaultValue={today} />
        </Field>
        {visitType === "follow_up" ? (
          <Field>
            <FieldLabel htmlFor="fee-window">Free within (days)</FieldLabel>
            <Input id="fee-window" name="window" type="number" inputMode="numeric" min={1} max={365} step={1} aria-describedby="fee-window-note" />
            <FieldDescription id="fee-window-note">
              A follow-up is free when the last completed visit with the same doctor was this many days ago or less. Leave empty to always charge.
            </FieldDescription>
          </Field>
        ) : null}
        <div className="sm:col-span-2 lg:col-span-3 space-y-2">
          <InlineError error={create.error} title="The fee was not added" />
          <Button type="submit" disabled={create.isPending}>
            {create.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Plus aria-hidden />}
            Add fee
          </Button>
        </div>
      </form>
    </section>
  );
}

/** The price list (E01-S05-AC3, AC4, AC6): hospital prices and branch overrides side by side; HIS rows are read only. */
export function PriceList({ session }: { session: Session }) {
  const [editing, setEditing] = useState<string | null>(null);
  const fees = useQuery({ queryKey: queryKeys.feeItems, queryFn: ({ signal }) => getFeeItems(signal) });
  const doctors = useQuery({ queryKey: queryKeys.doctors("all"), queryFn: ({ signal }) => getDoctors({}, signal) });
  const inPlan = hasFeature(session, FEATURES.departments);
  const departments = useQuery({ queryKey: queryKeys.orgDepartments, queryFn: ({ signal }) => getDepartments(signal), enabled: inPlan });
  const manages = can(session, "fees.manage");

  if (fees.isPending) return <LoadingState label="Loading the price list" rows={4} />;
  if (fees.isLoadingError) return <ErrorState what="the price list" error={fees.error} onRetry={() => fees.refetch()} />;
  const doctorList = doctors.data?.items ?? [];
  const departmentList = departments.data?.items ?? [];
  const names: Names = {
    branch: (id) => (id ? (session.branches.find((b) => b.id === id)?.name ?? "Another branch") : "Hospital price"),
    department: (id) => (id ? (departmentList.find((d) => d.id === id)?.name ?? "A department") : null),
    doctor: (id) => (id ? (doctorList.find((d) => d.id === id)?.name ?? "A doctor") : null),
  };
  const rows = [...fees.data].sort(
    (a, b) =>
      VISIT_TYPES.indexOf(a.visit_type) - VISIT_TYPES.indexOf(b.visit_type) ||
      appliesTo(a, names).localeCompare(appliesTo(b, names)) ||
      Number(a.branch_id !== null) - Number(b.branch_id !== null) ||
      a.effective_from.localeCompare(b.effective_from),
  );
  return (
    <div className="space-y-6">
      <RefetchNotice query={fees} what="the price list" />
      {rows.length === 0 ? (
        <EmptyState icon={IndianRupee} title="No fees yet" description="Add the hospital price for each visit type, then any branch that charges differently." />
      ) : (
        <div className="overflow-x-auto rounded-xl border bg-card">
          <table className="w-full text-left text-body-sm">
            <caption className="sr-only">Fees by visit type; a branch price replaces the hospital price at that branch</caption>
            <thead className="border-b text-muted-foreground">
              <tr>
                <th scope="col" className="px-4 py-2 font-medium">Visit type</th>
                <th scope="col" className="px-4 py-2 font-medium">Applies to</th>
                <th scope="col" className="px-4 py-2 font-medium">Where</th>
                <th scope="col" className="px-4 py-2 text-right font-medium">Fee</th>
                <th scope="col" className="px-4 py-2 font-medium">Effective</th>
                <th scope="col" className="px-4 py-2 font-medium">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((item) => (
                <tr key={item.id} className="align-top">
                  <td className="px-4 py-2">{VISIT_TYPE_NAMES[item.visit_type]}</td>
                  <td className="px-4 py-2">{appliesTo(item, names)}</td>
                  <td className="px-4 py-2">
                    {item.branch_id ? names.branch(item.branch_id) : <Pill tone="neutral">Hospital price</Pill>}
                  </td>
                  <td className="px-4 py-2 text-right font-semibold tabular-nums">
                    {formatPaise(item.fee_paise)}
                    {item.follow_up_window_days !== null ? (
                      <span className="block text-body-sm font-normal text-muted-foreground">free within {item.follow_up_window_days} days</span>
                    ) : null}
                  </td>
                  <td className="px-4 py-2">
                    {formatLongDate(item.effective_from)}
                    {item.effective_to ? ` to ${formatLongDate(item.effective_to)}` : " onwards"}
                  </td>
                  <td className="px-4 py-2">
                    {item.read_only ? (
                      <span className="text-muted-foreground">
                        From HIS{item.synced_at ? `, synced ${formatRelative(item.synced_at)}` : ""}
                      </span>
                    ) : manages && editing !== item.id ? (
                      <Button size="sm" variant="outline" onClick={() => setEditing(item.id)}>
                        Change
                      </Button>
                    ) : null}
                    {editing === item.id ? <ChangeFee item={item} onDone={() => setEditing(null)} /> : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {manages ? <AddFee session={session} doctors={doctorList} departments={departmentList.filter((d) => d.status === "active")} /> : null}
    </div>
  );
}
