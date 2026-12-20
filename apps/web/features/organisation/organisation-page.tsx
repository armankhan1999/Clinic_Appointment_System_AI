"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, CalendarOff, LoaderCircle, Pencil, Plus, Power, Stethoscope, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import {
  addHoliday,
  createBranch,
  createDepartment,
  deleteDepartment,
  getBranches,
  getDepartments,
  getHolidays,
  getMappingReview,
  linkDoctorToDepartment,
  removeHoliday,
  setBranchActive,
  updateDepartment,
  type Department,
  type Holiday,
  type NewBranch,
  type OrgBranch,
} from "@/lib/api/org";
import type { Session } from "@/lib/api/schemas";
import { useClinicToday } from "@/lib/clinic-today";
import { formatLongDate } from "@/lib/dates";
import { can } from "@/lib/permissions";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";

import { PriceList } from "./price-list";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Checkbox } from "@slotsense/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@slotsense/ui/dialog";
import { Field, FieldDescription, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@slotsense/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@slotsense/ui/tabs";

const DEPARTMENTS_FEATURE = "F1.departments";
const EVERY_BRANCH = "all";

/** The open go-live items behind a refused activation (E01-S02-AC2); the server's message says how many. Other
 * refusals, such as BRANCH_HAS_FUTURE_APPOINTMENTS or PLAN_LIMIT_REACHED, explain themselves in that message. */
function branchRefusal(error: unknown): string | null {
  if (!isApiError(error) || error.code !== "GOLIVE_CHECKLIST_INCOMPLETE") return null;
  const open = Array.isArray(error.details.open_items) ? error.details.open_items : [];
  const names = open
    .map((item: unknown) => (typeof item === "object" && item !== null && "item_code" in item ? String(item.item_code) : ""))
    .filter(Boolean)
    .map((code) => code.replaceAll("_", " "));
  return names.length ? `Still open: ${names.join(", ")}.` : null;
}

function NewBranchDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [key, setKey] = useState(() => crypto.randomUUID());
  const [kind, setKind] = useState<NewBranch["kind"]>("hospital");
  const create = useMutation({
    mutationFn: (input: NewBranch) => createBranch(input, key),
    onSuccess: async (branch) => {
      notify({ tone: "success", title: "Branch added", description: `${branch.name} is set up. Activate it once its go-live checklist is done.` });
      setKey(crypto.randomUUID());
      onOpenChange(false);
      await queryClient.invalidateQueries({ queryKey: queryKeys.orgBranches });
    },
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (name: string) => String(data.get(name) ?? "").trim();
    create.mutate({
      code: text("code").toLowerCase(),
      name: text("name"),
      kind,
      address: text("address"),
      city: text("city"),
      state_code: text("state_code").toUpperCase(),
      pincode: text("pincode"),
      phone: text("phone"),
    });
  };
  const field = (name: string, label: string, props: React.ComponentProps<typeof Input> = {}) => (
    <Field>
      <FieldLabel htmlFor={`branch-${name}`}>{label}</FieldLabel>
      <Input id={`branch-${name}`} name={name} required {...props} />
    </Field>
  );
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>Add a branch</DialogTitle>
            <DialogDescription>It starts in setup: patients cannot book it until you activate it.</DialogDescription>
          </DialogHeader>
          <div className="grid gap-3 sm:grid-cols-2">
            {field("name", "Name", { maxLength: 120 })}
            {field("code", "Short code", { maxLength: 20, pattern: "[a-z0-9_]{2,20}", placeholder: "whitefield" })}
            <Field>
              <FieldLabel htmlFor="branch-kind">Kind</FieldLabel>
              <Select value={kind} onValueChange={(value) => setKind(value as NewBranch["kind"])}>
                <SelectTrigger id="branch-kind" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="hospital">Hospital</SelectItem>
                  <SelectItem value="clinic">Clinic</SelectItem>
                  <SelectItem value="satellite">Satellite centre</SelectItem>
                  <SelectItem value="diagnostic_centre">Diagnostic centre</SelectItem>
                </SelectContent>
              </Select>
            </Field>
            {field("phone", "Phone", { type: "tel", maxLength: 30 })}
            <div className="sm:col-span-2">{field("address", "Address", { maxLength: 500 })}</div>
            {field("city", "City", { maxLength: 80 })}
            {field("state_code", "State code", { maxLength: 2, pattern: "[A-Za-z]{2}", placeholder: "KA" })}
            {field("pincode", "PIN code", { inputMode: "numeric", maxLength: 6, pattern: "[1-9][0-9]{5}" })}
          </div>
          <InlineError error={create.error} title="The branch was not added" />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Plus aria-hidden />}
              Add branch
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function BranchesSection({ session }: { session: Session }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const branches = useQuery({ queryKey: queryKeys.orgBranches, queryFn: ({ signal }) => getBranches(signal) });
  const [adding, setAdding] = useState(false);
  const [switching, setSwitching] = useState<OrgBranch | null>(null);
  const manages = can(session, "organisation.manage");
  const toggle = useMutation({
    mutationFn: (branch: OrgBranch) => setBranchActive(branch.id, branch.status !== "active"),
    onSuccess: async (branch) => {
      notify({ tone: "success", title: branch.status === "active" ? "Branch activated" : "Branch deactivated", description: branch.name });
      setSwitching(null);
      await queryClient.invalidateQueries({ queryKey: queryKeys.orgBranches });
    },
  });

  if (branches.isPending) return <LoadingState label="Loading branches" rows={3} />;
  if (branches.isLoadingError) return <ErrorState what="the branches" error={branches.error} onRetry={() => branches.refetch()} />;
  const items = branches.data.items;
  return (
    <section aria-labelledby="branches-heading" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="branches-heading" className="text-title font-medium">
          Branches
        </h2>
        {manages ? (
          <Button onClick={() => setAdding(true)}>
            <Plus aria-hidden />
            Add a branch
          </Button>
        ) : null}
      </div>
      <RefetchNotice query={branches} what="the branches" />
      {items.length === 0 ? (
        <EmptyState icon={Building2} title="No branches yet" description="Add the hospital's first branch to start." />
      ) : (
        <ul className="divide-y rounded-xl border bg-card">
          {items.map((branch) => (
            <li key={branch.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
              <div className="min-w-0">
                <p className="font-semibold">
                  <Link href={`/settings/branches/${branch.id}`} className="underline-offset-4 hover:underline">
                    {branch.name}
                  </Link>{" "}
                  <span className="text-caption text-muted-foreground">({branch.code})</span>
                </p>
                <p className="text-body-sm text-muted-foreground">
                  {[branch.address, branch.city, branch.pincode].filter(Boolean).join(", ")}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <Pill tone={branch.status === "active" ? "booked" : "neutral"}>{branch.status === "active" ? "Active" : branch.status === "setup" ? "In setup" : "Inactive"}</Pill>
                {manages ? (
                  <Button variant="outline" size="sm" onClick={() => setSwitching(branch)}>
                    <Power aria-hidden />
                    {branch.status === "active" ? "Deactivate" : "Activate"}
                  </Button>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      )}
      <NewBranchDialog open={adding} onOpenChange={setAdding} />
      <ConfirmDialog
        open={switching !== null}
        onOpenChange={(open) => {
          if (!open) {
            setSwitching(null);
            toggle.reset();
          }
        }}
        title={switching?.status === "active" ? `Deactivate ${switching.name}?` : `Activate ${switching?.name ?? ""}?`}
        description={
          <>
            <p>
              {switching?.status === "active"
                ? "Patients can no longer book it. A branch with booked appointments ahead cannot be deactivated."
                : "Patients can book it once it is active. Its go-live checklist must be complete."}
            </p>
            {branchRefusal(toggle.error) ? <p className="font-semibold">{branchRefusal(toggle.error)}</p> : null}
          </>
        }
        confirmLabel={switching?.status === "active" ? "Deactivate" : "Activate"}
        destructive={switching?.status === "active"}
        pending={toggle.isPending}
        error={toggle.error}
        onConfirm={() => (switching ? toggle.mutate(switching) : undefined)}
      />
    </section>
  );
}

function DepartmentRow({ department, branches, manages }: { department: Department; branches: Session["branches"]; manages: boolean }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [renaming, setRenaming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.orgDepartments }),
      queryClient.invalidateQueries({ queryKey: queryKeys.orgMappingReview }),
      queryClient.invalidateQueries({ queryKey: ["doctors"] }),
    ]);
  const change = useMutation({
    mutationFn: (change: Parameters<typeof updateDepartment>[1]) => updateDepartment(department, change),
    onSuccess: async () => {
      setRenaming(false);
      await refresh();
    },
  });
  const remove = useMutation({
    mutationFn: () => deleteDepartment(department.id),
    onSuccess: async () => {
      notify({ tone: "success", title: "Department deleted", description: department.name });
      setDeleting(false);
      await refresh();
    },
  });
  const on = new Set(department.branch_ids);
  const active = department.status === "active";
  const rename = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const name = String(new FormData(event.currentTarget).get("name") ?? "").trim();
    if (name && name !== department.name) change.mutate({ name });
    else setRenaming(false);
  };
  return (
    <li className="space-y-2 px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {renaming ? (
          <form onSubmit={rename} className="flex flex-wrap items-end gap-2">
            <Field className="w-64">
              <FieldLabel htmlFor={`rename-${department.id}`}>New name</FieldLabel>
              <Input id={`rename-${department.id}`} name="name" defaultValue={department.name} maxLength={120} required autoFocus />
            </Field>
            <Button type="submit" size="sm" disabled={change.isPending}>
              Save
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setRenaming(false)}>
              Cancel
            </Button>
          </form>
        ) : (
          <p className="flex flex-wrap items-center gap-2 font-semibold">
            {department.name}
            {department.is_emergency ? <Pill tone="emergency">Emergency</Pill> : null}
            {!active ? <Pill tone="neutral">Switched off</Pill> : null}
            {department.missing_languages.includes("hi") ? <Pill tone="attention">Missing Hindi name</Pill> : null}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-body-sm text-muted-foreground">
            {department.doctor_count} doctor{department.doctor_count === 1 ? "" : "s"}
          </span>
          {manages && !renaming ? (
            <>
              <Button size="sm" variant="ghost" onClick={() => setRenaming(true)}>
                <Pencil aria-hidden />
                Rename
              </Button>
              <Button size="sm" variant="outline" disabled={change.isPending} onClick={() => change.mutate({ status: active ? "inactive" : "active" })}>
                <Power aria-hidden />
                {active ? "Switch off" : "Switch on"}
              </Button>
              {department.doctor_count === 0 ? (
                <Button size="sm" variant="ghost" aria-label={`Delete ${department.name}`} onClick={() => setDeleting(true)}>
                  <Trash2 aria-hidden />
                  Delete
                </Button>
              ) : null}
            </>
          ) : null}
        </div>
      </div>
      {branches.length > 0 ? (
        <fieldset className="flex flex-wrap gap-x-4 gap-y-2" disabled={!manages || change.isPending}>
          <legend className="sr-only">Branches offering {department.name}</legend>
          {branches.map((branch) => {
            const id = `dept-${department.id}-${branch.id}`;
            return (
              <Field key={branch.id} orientation="horizontal" className="w-auto">
                <Checkbox
                  id={id}
                  checked={on.has(branch.id)}
                  onCheckedChange={(checked) => {
                    const next = new Set(on);
                    if (checked === true) next.add(branch.id);
                    else next.delete(branch.id);
                    change.mutate({ branch_ids: [...next] });
                  }}
                />
                <FieldLabel htmlFor={id}>{branch.name}</FieldLabel>
              </Field>
            );
          })}
        </fieldset>
      ) : null}
      <InlineError error={change.error} title={`${department.name} was not changed`} />
      <ConfirmDialog
        open={deleting}
        onOpenChange={(open) => {
          setDeleting(open);
          if (!open) remove.reset();
        }}
        title={`Delete ${department.name}?`}
        description={<p>Only a department no doctor or appointment uses can be deleted. Otherwise switch it off: it is hidden from booking and past appointments keep it.</p>}
        confirmLabel="Delete department"
        destructive
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() => remove.mutate()}
      />
    </li>
  );
}

function DepartmentsSection({ session }: { session: Session }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const inPlan = session.entitlements.includes(DEPARTMENTS_FEATURE);
  const manages = can(session, "departments.manage");
  const catalogue = useQuery({ queryKey: queryKeys.orgDepartments, queryFn: ({ signal }) => getDepartments(signal), enabled: inPlan });
  const review = useQuery({ queryKey: queryKeys.orgMappingReview, queryFn: ({ signal }) => getMappingReview(signal), enabled: inPlan });
  const [starter, setStarter] = useState("");
  const [key, setKey] = useState(() => crypto.randomUUID());
  const adopt = useMutation({
    mutationFn: (code: string) => createDepartment({ specialty_code: code, branch_ids: session.branches.map((b) => b.id) }, key),
    onSuccess: async (department) => {
      notify({ tone: "success", title: "Department added", description: `${department.name}: ${department.doctor_count} doctor(s) linked by their specialty.` });
      setStarter("");
      setKey(crypto.randomUUID());
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.orgDepartments }),
        queryClient.invalidateQueries({ queryKey: queryKeys.orgMappingReview }),
      ]);
    },
  });
  const link = useMutation({
    mutationFn: ({ departmentId, doctorId }: { departmentId: string; doctorId: string }) => linkDoctorToDepartment(departmentId, doctorId),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.orgDepartments }),
        queryClient.invalidateQueries({ queryKey: queryKeys.orgMappingReview }),
      ]),
  });

  if (!inPlan) {
    return (
      <EmptyState
        icon={Stethoscope}
        title="Departments come with the Hospital plan"
        description="On this plan each doctor keeps a single specialty label. Ask SlotSense AI support to change the plan."
      />
    );
  }
  if (catalogue.isPending) return <LoadingState label="Loading departments" rows={4} />;
  if (catalogue.isLoadingError) return <ErrorState what="the departments" error={catalogue.error} onRetry={() => catalogue.refetch()} />;
  const adopted = new Set(catalogue.data.items.map((d) => d.specialty_code));
  const offered = catalogue.data.starter.filter((s) => !adopted.has(s.code));
  const active = catalogue.data.items.filter((d) => d.status === "active");
  return (
    <div className="space-y-6">
      <section aria-labelledby="departments-heading" className="space-y-3">
        <h2 id="departments-heading" className="text-title font-medium">
          Departments and the branches that offer them
        </h2>
        <RefetchNotice query={catalogue} what="the departments" />
        {manages && offered.length > 0 ? (
          <div className="flex flex-wrap items-end gap-2">
            <Field className="w-72">
              <FieldLabel htmlFor="starter-specialty">Add from the specialty list</FieldLabel>
              <Select value={starter} onValueChange={setStarter}>
                <SelectTrigger id="starter-specialty" className="w-full">
                  <SelectValue placeholder="Choose a specialty" />
                </SelectTrigger>
                <SelectContent>
                  {offered.map((s) => (
                    <SelectItem key={s.code} value={s.code}>
                      {s.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Button disabled={!starter || adopt.isPending} onClick={() => adopt.mutate(starter)}>
              {adopt.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Plus aria-hidden />}
              Add department
            </Button>
          </div>
        ) : null}
        <InlineError error={adopt.error} title="The department was not added" />
        {catalogue.data.items.length === 0 ? (
          <EmptyState icon={Stethoscope} title="No departments yet" description="Add them from the specialty list." />
        ) : (
          <ul className="divide-y rounded-xl border bg-card">
            {catalogue.data.items.map((department) => (
              <DepartmentRow key={department.id} department={department} branches={session.branches} manages={manages} />
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="mapping-heading" className="space-y-3">
        <h2 id="mapping-heading" className="text-title font-medium">
          Doctors waiting for a department
        </h2>
        <p className="text-body-sm text-muted-foreground">
          Their specialty text matches no department, so nothing was guessed. Choose where each one belongs.
        </p>
        {review.isPending ? (
          <LoadingState label="Loading doctors to review" rows={2} />
        ) : review.isLoadingError ? (
          <ErrorState what="the doctors to review" error={review.error} onRetry={() => review.refetch()} />
        ) : review.data.items.length === 0 ? (
          <p className="text-body-sm">Every doctor has a department.</p>
        ) : (
          <ul className="divide-y rounded-xl border bg-card">
            {review.data.items.map((doctor) => (
              <li key={doctor.doctor_id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                <div>
                  <p className="font-semibold">{doctor.doctor_name}</p>
                  <p className="text-body-sm text-muted-foreground">Specialty on file: {doctor.specialty}</p>
                </div>
                {manages ? (
                  <Select onValueChange={(departmentId) => link.mutate({ departmentId, doctorId: doctor.doctor_id })} disabled={link.isPending}>
                    <SelectTrigger className="w-60" aria-label={`Department for ${doctor.doctor_name}`}>
                      <SelectValue placeholder="Choose a department" />
                    </SelectTrigger>
                    <SelectContent>
                      {active.map((d) => (
                        <SelectItem key={d.id} value={d.id}>
                          {d.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        <InlineError error={link.error} title="The doctor was not linked" />
      </section>
    </div>
  );
}

function HolidaysSection({ session }: { session: Session }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const today = useClinicToday();
  const year = today.slice(0, 4);
  const from = `${year}-01-01`;
  const to = `${year}-12-31`;
  const holidays = useQuery({ queryKey: queryKeys.holidays(year), queryFn: ({ signal }) => getHolidays(from, to, signal) });
  const [where, setWhere] = useState(EVERY_BRANCH);
  const [shortDay, setShortDay] = useState(false);
  const [removing, setRemoving] = useState<Holiday | null>(null);
  const managesHospital = can(session, "organisation.manage");
  const managesBranch = can(session, "branches.manage");
  const branchName = (id: string | null) => (id ? (session.branches.find((b) => b.id === id)?.name ?? "One branch") : "All branches");
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.holidaysAll }),
      queryClient.invalidateQueries({ queryKey: queryKeys.availabilityAll }),
    ]);
  const add = useMutation({
    mutationFn: addHoliday,
    onSuccess: async (holiday) => {
      notify({ tone: "success", title: "Holiday added", description: `${holiday.name}, ${formatLongDate(holiday.date)}` });
      await refresh();
    },
  });
  const remove = useMutation({
    mutationFn: (holiday: Holiday) => removeHoliday(holiday.id),
    onSuccess: async () => {
      notify({ tone: "success", title: "Holiday removed", description: "Patients can book that day again." });
      setRemoving(null);
      await refresh();
    },
  });
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (name: string) => String(data.get(name) ?? "").trim();
    add.mutate({
      branch_id: where === EVERY_BRANCH ? null : where,
      date: text("date"),
      name: text("name"),
      kind: shortDay ? "reduced_hours" : "closed",
      open_from: shortDay ? text("open_from") : null,
      open_to: shortDay ? text("open_to") : null,
    });
  };
  const places = managesHospital ? [{ id: EVERY_BRANCH, name: "All branches" }, ...session.branches] : session.branches;
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      {managesHospital || managesBranch ? (
        <section aria-labelledby="add-holiday" className="space-y-4 rounded-xl border bg-card p-5">
          <h2 id="add-holiday" className="text-title font-medium">
            Add a holiday
          </h2>
          <form onSubmit={submit} className="space-y-3">
            <Field>
              <FieldLabel htmlFor="holiday-date">Day</FieldLabel>
              <Input id="holiday-date" name="date" type="date" min={today} required />
            </Field>
            <Field>
              <FieldLabel htmlFor="holiday-name">Name</FieldLabel>
              <Input id="holiday-name" name="name" maxLength={120} required placeholder="For example: Diwali" />
            </Field>
            <Field>
              <FieldLabel htmlFor="holiday-where">Where</FieldLabel>
              <Select value={managesHospital ? where : where === EVERY_BRANCH ? (session.branches[0]?.id ?? "") : where} onValueChange={setWhere}>
                <SelectTrigger id="holiday-where" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {places.map((place) => (
                    <SelectItem key={place.id} value={place.id}>
                      {place.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <Field orientation="horizontal">
              <Checkbox id="holiday-short" checked={shortDay} onCheckedChange={(value) => setShortDay(value === true)} />
              <FieldLabel htmlFor="holiday-short">Open for shorter hours instead of closed</FieldLabel>
            </Field>
            {shortDay ? (
              <div className="flex flex-wrap gap-3">
                <Field className="w-36">
                  <FieldLabel htmlFor="holiday-from">Opens</FieldLabel>
                  <Input id="holiday-from" name="open_from" type="time" required />
                </Field>
                <Field className="w-36">
                  <FieldLabel htmlFor="holiday-to">Closes</FieldLabel>
                  <Input id="holiday-to" name="open_to" type="time" required />
                </Field>
              </div>
            ) : null}
            <FieldDescription>Patients cannot book times the branch is closed. Bookings already made stay as they are.</FieldDescription>
            <InlineError error={add.error} title="The holiday was not added" />
            <Button type="submit" disabled={add.isPending}>
              {add.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <CalendarOff aria-hidden />}
              Add holiday
            </Button>
          </form>
        </section>
      ) : null}
      <section aria-labelledby="holiday-list" className="space-y-3">
        <h2 id="holiday-list" className="text-title font-medium">
          Holidays in {year}
        </h2>
        <RefetchNotice query={holidays} what="the holidays" />
        {holidays.isPending ? (
          <LoadingState label="Loading holidays" rows={3} />
        ) : holidays.isLoadingError ? (
          <ErrorState what="the holidays" error={holidays.error} onRetry={() => holidays.refetch()} />
        ) : holidays.data.items.length === 0 ? (
          <EmptyState icon={CalendarOff} title="No holidays this year" description="Every branch keeps its usual hours." />
        ) : (
          <ul className="divide-y rounded-xl border bg-card">
            {holidays.data.items.map((holiday) => (
              <li key={holiday.id} className="flex items-center justify-between gap-3 px-4 py-3">
                <div>
                  <p className="font-semibold">{holiday.name}</p>
                  <p className="text-body-sm text-muted-foreground">
                    {formatLongDate(holiday.date)} · {branchName(holiday.branch_id)} ·{" "}
                    {holiday.kind === "closed" ? "Closed" : `Open ${holiday.open_from}–${holiday.open_to}`}
                  </p>
                </div>
                {(holiday.branch_id === null ? managesHospital : managesBranch) ? (
                  <Button variant="ghost" size="sm" aria-label={`Remove ${holiday.name}`} onClick={() => setRemoving(holiday)}>
                    <Trash2 aria-hidden />
                    Remove
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(open) => {
          if (!open) {
            setRemoving(null);
            remove.reset();
          }
        }}
        title="Remove this holiday?"
        description={<p>{removing ? `${removing.name}, ${formatLongDate(removing.date)}` : ""}: patients can book that day again.</p>}
        confirmLabel="Remove holiday"
        destructive
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() => (removing ? remove.mutate(removing) : undefined)}
      />
    </div>
  );
}

/** Branches, departments and holidays of the hospital (E01-S01 to E01-S03). The API checks every change. */
export function OrganisationPage() {
  const session = useSession();
  if (session.isPending) return <LoadingState label="Loading" rows={3} />;
  if (session.isLoadingError || !session.data) return <ErrorState what="your session" error={session.error} onRetry={() => session.refetch()} />;
  return (
    <div className="space-y-6">
      <PageHeader title="Branches and departments" description="Where the hospital sees patients, what each branch offers and charges, and the days it closes." />
      <Tabs defaultValue="branches">
        <TabsList>
          <TabsTrigger value="branches">Branches</TabsTrigger>
          <TabsTrigger value="departments">Departments</TabsTrigger>
          <TabsTrigger value="holidays">Holidays</TabsTrigger>
          <TabsTrigger value="fees">Fees</TabsTrigger>
        </TabsList>
        <TabsContent value="branches" className="pt-4">
          <BranchesSection session={session.data} />
        </TabsContent>
        <TabsContent value="departments" className="pt-4">
          <DepartmentsSection session={session.data} />
        </TabsContent>
        <TabsContent value="holidays" className="pt-4">
          <HolidaysSection session={session.data} />
        </TabsContent>
        <TabsContent value="fees" className="pt-4">
          <PriceList session={session.data} />
        </TabsContent>
      </Tabs>
    </div>
  );
}
