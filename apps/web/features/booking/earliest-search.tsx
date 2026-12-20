"use client";

import { useQuery } from "@tanstack/react-query";
import { CalendarSearch } from "lucide-react";
import { useMemo, useState } from "react";

import { EmptyState, ErrorState, LoadingState, RefetchNotice } from "@/components/states";
import type { Session } from "@/lib/api/schemas";
import { dayIn, getEarliest, timeIn, type EarliestSlot } from "@/lib/api/scheduling";
import { formatInstantIn } from "@/lib/dates";
import { queryKeys } from "@/lib/query";
import { Button } from "@slotsense/ui/button";
import { Field, FieldLabel } from "@slotsense/ui/field";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@slotsense/ui/select";

const ANYWHERE = "any";
const ANY_LANGUAGE = "any";
const LANGUAGES = [
  { code: "hi", name: "Hindi" },
  { code: "kn", name: "Kannada" },
  { code: "ta", name: "Tamil" },
  { code: "te", name: "Telugu" },
  { code: "mr", name: "Marathi" },
  { code: "bn", name: "Bengali" },
];

export type PickedSlot = { doctorId: string; date: string; start: string; timeLabel: string };

/**
 * Earliest times for a department at every branch the caller works for, next 7 days (E01-S08-AC1 to AC6).
 * Picking one fills the doctor, day and time of the booking below; booking still checks the slot again.
 */
export function EarliestSearch({ session, onPick }: { session: Session; onPick: (slot: PickedSlot) => void }) {
  const departments = useMemo(() => {
    const seen = new Map<string, string>();
    for (const branch of session.branches) for (const d of branch.departments) seen.set(d.id, d.name);
    return [...seen].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name));
  }, [session.branches]);
  const [departmentId, setDepartmentId] = useState("");
  const [near, setNear] = useState(ANYWHERE);
  const [language, setLanguage] = useState(ANY_LANGUAGE);
  const search = { departmentId, nearBranchId: near === ANYWHERE ? null : near, language: language === ANY_LANGUAGE ? null : language, days: 7 };
  const result = useQuery({
    queryKey: queryKeys.earliest(search.departmentId, search.nearBranchId, search.language),
    queryFn: ({ signal }) => getEarliest(search, signal),
    enabled: departmentId !== "",
  });

  if (departments.length === 0) return null;
  const pick = (slot: EarliestSlot, timeZone: string) =>
    onPick({ doctorId: slot.doctor_id, date: dayIn(slot.start, timeZone), start: slot.start, timeLabel: timeIn(slot.start, timeZone) });

  return (
    <section aria-labelledby="earliest-heading" className="space-y-4 rounded-xl border bg-card p-5">
      <div>
        <h2 id="earliest-heading" className="text-title font-medium">
          Earliest times at any branch
        </h2>
        <p className="text-body-sm text-muted-foreground">The next 7 days, nearest branch first when you give the caller&apos;s area.</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field>
          <FieldLabel htmlFor="earliest-department">Department</FieldLabel>
          <Select value={departmentId} onValueChange={setDepartmentId}>
            <SelectTrigger id="earliest-department" className="w-full">
              <SelectValue placeholder="Choose a department" />
            </SelectTrigger>
            <SelectContent>
              {departments.map((d) => (
                <SelectItem key={d.id} value={d.id}>
                  {d.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <Field>
          <FieldLabel htmlFor="earliest-near">Caller&apos;s area</FieldLabel>
          <Select value={near} onValueChange={setNear}>
            <SelectTrigger id="earliest-near" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ANYWHERE}>Any branch</SelectItem>
              {session.branches.map((b) => (
                <SelectItem key={b.id} value={b.id}>
                  Near {b.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        <Field>
          <FieldLabel htmlFor="earliest-language">Doctor speaks</FieldLabel>
          <Select value={language} onValueChange={setLanguage}>
            <SelectTrigger id="earliest-language" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ANY_LANGUAGE}>Any language</SelectItem>
              {LANGUAGES.map((l) => (
                <SelectItem key={l.code} value={l.code}>
                  {l.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
      </div>
      {departmentId === "" ? null : result.isPending ? (
        <LoadingState label="Finding the earliest times" rows={3} />
      ) : result.isLoadingError ? (
        <ErrorState what="the earliest times" error={result.error} onRetry={() => result.refetch()} />
      ) : result.data.branches.every((b) => b.slots.length === 0) ? (
        <EmptyState icon={CalendarSearch} title="No free time in the next 7 days" description="Try another department, or book further ahead with a doctor below." />
      ) : (
        <div className="space-y-4">
          <RefetchNotice query={result} what="the earliest times" />
          {result.data.branches.map((branch) => (
            <section key={branch.branch_id} aria-label={branch.branch_name} className="space-y-2">
              <h3 className="font-semibold">
                {branch.branch_name}
                {branch.distance_km !== null ? <span className="font-normal text-muted-foreground"> · {branch.distance_km} km</span> : null}
                {branch.availability_unconfirmed ? <span className="ml-2 text-caption text-status-attention">Availability unconfirmed</span> : null}
              </h3>
              {branch.slots.length === 0 ? (
                <p className="text-body-sm text-muted-foreground">No free time in the next 7 days.</p>
              ) : (
                <ul className="flex flex-wrap gap-2">
                  {branch.slots.map((slot) => {
                    const when = formatInstantIn(slot.start, branch.time_zone);
                    return (
                      <li key={`${slot.doctor_id}-${slot.start}`}>
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={!slot.bookable}
                          aria-label={`${slot.doctor_name}, ${branch.branch_name}, ${when}${slot.availability_unconfirmed ? ", availability unconfirmed" : ""}`}
                          onClick={() => pick(slot, branch.time_zone)}
                        >
                          {when} · {slot.doctor_name}
                          {slot.availability_unconfirmed ? " (unconfirmed)" : ""}
                        </Button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>
          ))}
        </div>
      )}
    </section>
  );
}
