"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, LoaderCircle, Plus, Save, Trash2, TriangleAlert, Undo2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import {
  useFieldArray,
  useForm,
  useWatch,
  type Control,
  type FieldErrors,
  type UseFormRegister,
  type UseFormTrigger,
} from "react-hook-form";

import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import { Button } from "@slotsense/ui/button";
import { Checkbox } from "@slotsense/ui/checkbox";
import { Field, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@slotsense/ui/select";
import { isApiError } from "@slotsense/api-client/errors";
import type { Versioned } from "@slotsense/api-client/client";
import { getRoster, previewRoster, saveRoster } from "@/lib/api/endpoints";
import type { AffectedBooking, Roster, ScheduleBlock } from "@/lib/api/schemas";
import { useClinicTimeZone } from "@/lib/clinic-today";
import { formatInstantIn, formatRelative, formatUtcTimestamp } from "@/lib/dates";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import {
  MAX_SLOT_MINUTES,
  MIN_SLOT_MINUTES,
  WEEKDAYS,
  blocksToForm,
  emptyBlock,
  formToBlocks,
  leftoverMinutes,
  weeklyScheduleFormSchema,
  type WeeklyScheduleForm,
} from "@/lib/validation/schedule";
import { cn } from "@slotsense/ui/utils";

const IN_PERSON = "in_person";
const ANY_DEPARTMENT = "any";

type Place = { id: string; name: string };

function FieldMessage({ id, message }: { id: string; message?: string }) {
  if (!message) return null;
  return (
    <p id={id} role="alert" className="text-body-sm text-destructive">
      {message}
    </p>
  );
}

function DayEditor({
  dayIndex,
  control,
  register,
  errors,
  trigger,
  departments,
  readOnly,
}: {
  dayIndex: number;
  control: Control<WeeklyScheduleForm>;
  register: UseFormRegister<WeeklyScheduleForm>;
  errors: FieldErrors<WeeklyScheduleForm>;
  trigger: UseFormTrigger<WeeklyScheduleForm>;
  departments: Place[];
  readOnly: boolean;
}) {
  const { fields, append, remove, update } = useFieldArray({ control, name: `days.${dayIndex}.blocks` });
  const blocks = useWatch({ control, name: `days.${dayIndex}.blocks` });
  const day = WEEKDAYS[dayIndex];
  const headingId = `day-${dayIndex}`;
  // An overlap error sits on the other block, so check the whole day whenever one field changes.
  const revalidateDay = () => void trigger(`days.${dayIndex}.blocks`);

  return (
    <section aria-labelledby={headingId} className="grid gap-3 border-b px-4 py-4 last:border-b-0 md:grid-cols-[9rem_1fr]">
      <div>
        <h3 id={headingId} className="font-bold">
          {day}
        </h3>
        <p className="text-caption text-muted-foreground">{fields.length === 0 ? "Not working" : `${fields.length} block${fields.length === 1 ? "" : "s"}`}</p>
      </div>
      <div className="space-y-3">
        {fields.map((field, blockIndex) => {
          const blockErrors = errors.days?.[dayIndex]?.blocks?.[blockIndex];
          const base = `d${dayIndex}-b${blockIndex}`;
          const current = blocks?.[blockIndex];
          const leftover = current ? leftoverMinutes(current) : 0;
          return (
            <fieldset key={field.id} disabled={readOnly} className="rounded-lg border bg-background/60 p-3">
              <legend className="sr-only">
                {day}, block {blockIndex + 1}
              </legend>
              <div className="flex flex-wrap items-end gap-3">
                <div className="flex flex-col gap-1">
                  <label htmlFor={`${base}-start`} className="text-body-sm font-medium">
                    Starts
                  </label>
                  <Input
                    id={`${base}-start`}
                    type="time"
                    className="w-32"
                    aria-invalid={!!blockErrors?.start}
                    aria-describedby={blockErrors?.start ? `${base}-start-error` : undefined}
                    {...register(`days.${dayIndex}.blocks.${blockIndex}.start`, { onBlur: revalidateDay })}
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label htmlFor={`${base}-end`} className="text-body-sm font-medium">
                    Ends
                  </label>
                  <Input
                    id={`${base}-end`}
                    type="time"
                    className="w-32"
                    aria-invalid={!!blockErrors?.end}
                    aria-describedby={blockErrors?.end ? `${base}-end-error` : undefined}
                    {...register(`days.${dayIndex}.blocks.${blockIndex}.end`, { onBlur: revalidateDay })}
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label htmlFor={`${base}-slot`} className="text-body-sm font-medium">
                    Slot length (minutes)
                  </label>
                  <Input
                    id={`${base}-slot`}
                    type="number"
                    inputMode="numeric"
                    min={MIN_SLOT_MINUTES}
                    max={MAX_SLOT_MINUTES}
                    step={5}
                    className="w-28"
                    aria-invalid={!!blockErrors?.slot_minutes}
                    aria-describedby={blockErrors?.slot_minutes ? `${base}-slot-error` : undefined}
                    {...register(`days.${dayIndex}.blocks.${blockIndex}.slot_minutes`, { valueAsNumber: true, onBlur: revalidateDay })}
                  />
                </div>
                {departments.length > 0 && current ? (
                  <div className="flex flex-col gap-1">
                    <label htmlFor={`${base}-department`} className="text-body-sm font-medium">
                      Department
                    </label>
                    <Select
                      value={current.department_id || ANY_DEPARTMENT}
                      disabled={readOnly}
                      onValueChange={(value) =>
                        update(blockIndex, { ...current, department_id: value === ANY_DEPARTMENT ? "" : value })
                      }
                    >
                      <SelectTrigger id={`${base}-department`} className="w-48">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value={ANY_DEPARTMENT}>Any of the doctor&apos;s departments</SelectItem>
                        {departments.map((department) => (
                          <SelectItem key={department.id} value={department.id}>
                            {department.name}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                ) : null}
                {readOnly ? null : (
                  <Button
                    type="button"
                    variant="ghost"
                    aria-label={`Remove ${day} block ${blockIndex + 1}`}
                    onClick={() => remove(blockIndex)}
                  >
                    <Trash2 aria-hidden />
                    Remove
                  </Button>
                )}
              </div>
              <div className="mt-2 space-y-1">
                <FieldMessage id={`${base}-start-error`} message={blockErrors?.start?.message} />
                <FieldMessage id={`${base}-end-error`} message={blockErrors?.end?.message} />
                <FieldMessage id={`${base}-slot-error`} message={blockErrors?.slot_minutes?.message} />
                {leftover > 0 && !blockErrors ? (
                  <p className="text-caption text-muted-foreground">
                    The last {leftover} minutes are too short for a full slot and won&apos;t be bookable.
                  </p>
                ) : null}
              </div>
            </fieldset>
          );
        })}
        {readOnly ? null : (
          <Button type="button" variant="outline" size="sm" onClick={() => append(emptyBlock())}>
            <Plus aria-hidden />
            {fields.length === 0 ? `Add hours on ${day}` : "Add another block"}
          </Button>
        )}
      </div>
    </section>
  );
}

/** The message for a refused save that the generic error box would not explain. */
function saveProblem(error: unknown): string | null {
  if (!isApiError(error)) return null;
  if (error.status === 412 || error.code === "PRECONDITION_FAILED") {
    return "Someone else changed this doctor's hours while you were editing. Discard your changes to load theirs, then make yours again.";
  }
  return null;
}

function AffectedBookings({ affected }: { affected: AffectedBooking[] }) {
  const zone = useClinicTimeZone();
  return (
    <ul className="divide-y rounded-lg border bg-card">
      {affected.map((booking) => (
        <li key={booking.appointment_id} className="flex flex-wrap justify-between gap-2 px-3 py-2 text-body-sm">
          <span className="font-medium">{booking.reference}</span>
          <span className="text-muted-foreground">{zone ? formatInstantIn(booking.start, zone) : formatUtcTimestamp(booking.start)}</span>
        </li>
      ))}
    </ul>
  );
}

type Review = { sessions: ScheduleBlock[]; affected: AffectedBooking[] };

/** The in-person sessions at one branch: the ones a save replaces (video sessions are kept as they are). */
function inPersonAt(roster: Roster, branchId: string) {
  return roster.sessions.filter((each) => each.branch_id === branchId && each.consult_mode === IN_PERSON);
}

/** One branch's week: edits, the check for bookings left outside the new hours, and the versioned save. */
function BranchWeek({
  doctorId,
  doctorName,
  branchId,
  departments,
  roster,
  query,
  onDirtyChange,
}: {
  doctorId: string;
  doctorName: string;
  branchId: string;
  departments: Place[];
  roster: Versioned<Roster>;
  query: Parameters<typeof RefetchNotice>[0]["query"];
  onDirtyChange: (dirty: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [review, setReview] = useState<Review | null>(null);
  const [acknowledged, setAcknowledged] = useState(false);
  const shown = roster.data.branches.find((branch) => branch.branch_id === branchId);
  const managedByHis = shown?.managed_by_his ?? false;
  const stored = useMemo(() => inPersonAt(roster.data, branchId), [roster, branchId]);

  const form = useForm<WeeklyScheduleForm>({
    resolver: zodResolver(weeklyScheduleFormSchema),
    defaultValues: blocksToForm(stored),
    mode: "onBlur",
    reValidateMode: "onChange",
  });

  useEffect(() => {
    // A later refresh must never overwrite hours the admin is still editing.
    if (!form.formState.isDirty) form.reset(blocksToForm(stored));
  }, [stored, form]);

  const { isDirty } = form.formState;
  useEffect(() => {
    onDirtyChange(isDirty);
    if (!isDirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [isDirty, onDirtyChange]);

  const save = useMutation({
    mutationFn: ({ sessions, confirmAffected }: { sessions: ScheduleBlock[]; confirmAffected: boolean }) =>
      saveRoster(doctorId, branchId, sessions, { confirmAffected, etag: roster.etag ?? "" }),
    onSuccess: async (saved) => {
      queryClient.setQueryData(queryKeys.weeklySchedule(doctorId), { data: saved.data.roster, etag: saved.etag });
      const queued = saved.data.queued.length;
      setReview(null);
      setAcknowledged(false);
      form.reset(blocksToForm(inPersonAt(saved.data.roster, branchId)));
      notify({
        tone: "success",
        title: "Weekly hours saved",
        description:
          queued > 0
            ? `${queued} booking${queued === 1 ? "" : "s"} went to the front desk to reschedule. New bookings for ${doctorName} use these hours.`
            : `New bookings for ${doctorName} use these hours.`,
      });
      await queryClient.invalidateQueries({ queryKey: queryKeys.availabilityAll });
    },
  });

  const check = useMutation({
    mutationFn: (sessions: ScheduleBlock[]) => previewRoster(doctorId, branchId, sessions),
    onSuccess: ({ affected }, sessions) => {
      if (affected.length === 0) save.mutate({ sessions, confirmAffected: false });
      else setReview({ sessions, affected });
    },
  });

  const busy = check.isPending || save.isPending;
  const hasErrors = Object.keys(form.formState.errors).length > 0;
  const conflict = saveProblem(save.error);

  return (
    <form
      noValidate
      onSubmit={form.handleSubmit((values) => {
        save.reset();
        check.mutate(formToBlocks(values));
      })}
      className="space-y-4"
    >
      <RefetchNotice query={query} what="the weekly hours" />
      {managedByHis ? (
        <p role="note" className="rounded-lg border bg-muted/40 p-3 text-body-sm">
          <span className="font-semibold">From HIS.</span> This branch takes its slots from its hospital system, so its hours
          are changed there and shown here read-only.{" "}
          {shown?.last_synced_at ? `Last synced ${formatRelative(shown.last_synced_at)}.` : "Not synced yet."}
        </p>
      ) : (
        <p className="text-muted-foreground">
          Add one block per working stretch; a gap between blocks is a break. Slots must be {MIN_SLOT_MINUTES}–{MAX_SLOT_MINUTES} minutes (usually 15).
        </p>
      )}
      <div className="rounded-xl border bg-card">
        {WEEKDAYS.map((_, dayIndex) => (
          <DayEditor
            key={dayIndex}
            dayIndex={dayIndex}
            control={form.control}
            register={form.register}
            errors={form.formState.errors}
            trigger={form.trigger}
            departments={departments}
            readOnly={managedByHis}
          />
        ))}
      </div>

      {review ? (
        <div role="alert" className="space-y-3 rounded-lg border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3">
          <p className="flex items-center gap-2 font-semibold text-status-attention">
            <TriangleAlert aria-hidden className="size-5" />
            {review.affected.length} booked appointment{review.affected.length === 1 ? " falls" : "s fall"} outside the new hours
          </p>
          <p className="text-body-sm">Nothing is cancelled. They go to the front desk&apos;s list to reschedule with each patient.</p>
          <AffectedBookings affected={review.affected} />
          <Field orientation="horizontal">
            <Checkbox id="confirm-roster-affected" checked={acknowledged} onCheckedChange={(v) => setAcknowledged(v === true)} />
            <FieldLabel htmlFor="confirm-roster-affected">
              {review.affected.length === 1
                ? "Send this booking to the front desk to reschedule"
                : `Send these ${review.affected.length} bookings to the front desk to reschedule`}
            </FieldLabel>
          </Field>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              disabled={!acknowledged || save.isPending}
              onClick={() => save.mutate({ sessions: review.sessions, confirmAffected: true })}
            >
              {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
              Save and send {review.affected.length} to the front desk
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={save.isPending}
              onClick={() => {
                setReview(null);
                setAcknowledged(false);
              }}
            >
              Keep editing
            </Button>
          </div>
        </div>
      ) : null}

      {managedByHis ? null : (
        <div
          className={cn(
            "sticky bottom-0 z-10 -mx-1 space-y-3 rounded-xl border bg-card p-4 shadow-[var(--shadow-overlay)]",
            !isDirty && !save.error && "shadow-none",
          )}
        >
          {hasErrors ? (
            <p role="alert" className="text-body-sm text-destructive">
              Fix the highlighted times before saving.
            </p>
          ) : null}
          {conflict ? (
            <p role="alert" className="text-body-sm text-destructive">
              {conflict}
            </p>
          ) : (
            <InlineError error={save.error ?? check.error} title="The weekly hours were not saved" />
          )}
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" disabled={!isDirty || busy || review !== null}>
              {busy ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
              Save weekly hours
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={!isDirty || busy}
              onClick={() => {
                form.reset(blocksToForm(stored));
                setReview(null);
                setAcknowledged(false);
                save.reset();
                check.reset();
                if (conflict) void queryClient.invalidateQueries({ queryKey: queryKeys.weeklySchedule(doctorId) });
              }}
            >
              <Undo2 aria-hidden />
              Discard changes
            </Button>
            <span className="text-body-sm text-muted-foreground" aria-live="polite">
              {isDirty ? "You have unsaved changes." : "All changes saved."}
            </span>
          </div>
        </div>
      )}
    </form>
  );
}

/** A doctor's weekly hours per branch (E6-S3-AC1/AC2, E01-S04). Breaks are the gaps between blocks. */
export function ScheduleEditor({ doctorId, doctorName }: { doctorId: string; doctorName: string }) {
  const session = useSession();
  const roster = useQuery({
    queryKey: queryKeys.weeklySchedule(doctorId),
    queryFn: ({ signal }) => getRoster(doctorId, signal),
    refetchOnWindowFocus: false,
  });
  const [chosen, setChosen] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);

  if (roster.isPending || session.isPending) return <LoadingState label="Loading weekly hours" rows={7} />;
  if (roster.isLoadingError) return <ErrorState what="the weekly hours" error={roster.error} onRetry={() => roster.refetch()} />;

  const reachable = session.data?.branches ?? [];
  const branches: Place[] = [
    ...roster.data.data.branches.map((branch) => ({ id: branch.branch_id, name: branch.branch_name })),
    ...reachable.filter((branch) => !roster.data.data.branches.some((shown) => shown.branch_id === branch.id)),
  ];
  const branchId = chosen ?? branches[0]?.id ?? null;
  if (branchId === null) {
    return (
      <EmptyState
        icon={Building2}
        title="No branch to set hours for"
        description="Your account does not reach an open branch. Ask a hospital admin to give you a branch role."
      />
    );
  }
  const departments = reachable.find((branch) => branch.id === branchId)?.departments ?? [];

  return (
    <div className="space-y-4">
      {branches.length > 1 ? (
        <div className="flex flex-wrap items-end gap-3">
          <div className="flex flex-col gap-1">
            <label htmlFor="roster-branch" className="text-body-sm font-medium">
              Branch
            </label>
            <Select value={branchId} onValueChange={setChosen} disabled={dirty}>
              <SelectTrigger id="roster-branch" className="w-64" aria-describedby={dirty ? "roster-branch-hint" : undefined}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {branches.map((branch) => (
                  <SelectItem key={branch.id} value={branch.id}>
                    {branch.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          {dirty ? (
            <p id="roster-branch-hint" className="text-body-sm text-muted-foreground">
              Save or discard this branch&apos;s changes to switch branch.
            </p>
          ) : null}
        </div>
      ) : null}
      <BranchWeek
        key={branchId}
        doctorId={doctorId}
        doctorName={doctorName}
        branchId={branchId}
        departments={departments}
        roster={roster.data}
        query={roster}
        onDirtyChange={setDirty}
      />
    </div>
  );
}
