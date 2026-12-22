"use client";

import { useQuery } from "@tanstack/react-query";
import { CalendarX2, EyeOff } from "lucide-react";
import { useState } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { getClinicToday } from "@/lib/api/endpoints";
import { getPerson, type PersonAppointment } from "@/lib/api/family";
import { formatInstantIn, formatLongDate } from "@/lib/dates";
import { queryKeys } from "@/lib/query";
import { Button } from "@slotsense/ui/button";

const SEX_NAMES: Record<string, string> = {
  female: "Female",
  male: "Male",
  other: "Other",
  undisclosed: "Not disclosed",
};

/**
 * One person with their appointments at every branch (E01-S07-AC3). Rows of branches the viewer's role does not
 * reach come from the API with branch, date and department only; the screen says so in text, not colour alone.
 */
export function PersonRecord({ personId }: { personId: string }) {
  const [pages, setPages] = useState<(string | null)[]>([null]);
  const before = pages[pages.length - 1];
  const person = useQuery({
    queryKey: queryKeys.person(personId, before),
    queryFn: ({ signal }) => getPerson(personId, before, signal),
  });
  const today = useQuery({ queryKey: queryKeys.clinicToday, queryFn: ({ signal }) => getClinicToday(signal) });

  if (person.isPending) return <LoadingState label="Loading the patient" />;
  if (person.isError) return <ErrorState what="the patient" error={person.error} onRetry={() => person.refetch()} />;
  const data = person.data;
  const facts = [
    data.date_of_birth ? `Born ${formatLongDate(data.date_of_birth)}` : "Date of birth not recorded",
    data.sex ? SEX_NAMES[data.sex] ?? data.sex : null,
    data.phone_last4 ? `Mobile ending ${data.phone_last4}` : null,
  ].filter(Boolean);
  const minimised = data.appointments.some((each) => !each.full);

  return (
    <>
      <PageHeader title={data.full_name || "Unnamed patient"} description={facts.join(" · ")} />
      <section aria-labelledby="visits-heading" className="rounded-xl border bg-card p-5">
        <h2 id="visits-heading" className="text-title font-medium">
          Appointments at every branch
        </h2>
        {minimised ? (
          <p className="mt-2 flex items-start gap-2 text-body-sm text-muted-foreground">
            <EyeOff aria-hidden className="mt-0.5 size-4 shrink-0" />
            Appointments at branches outside your role show only the branch, date and department.
          </p>
        ) : null}
        {data.appointments.length === 0 ? (
          <EmptyState icon={CalendarX2} title="No appointments yet" description="Appointments booked at any branch appear here." />
        ) : (
          <table className="mt-4 w-full text-body-sm">
            <caption className="sr-only">Appointments of {data.full_name}, newest first</caption>
            <thead className="text-left text-muted-foreground">
              <tr>
                <th scope="col" className="py-2 pr-3 font-medium">When</th>
                <th scope="col" className="py-2 pr-3 font-medium">Branch</th>
                <th scope="col" className="py-2 pr-3 font-medium">Department</th>
                <th scope="col" className="py-2 pr-3 font-medium">Doctor</th>
                <th scope="col" className="py-2 font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {data.appointments.map((visit, index) => (
                <VisitRow key={visit.appointment_id ?? `${visit.branch_id}-${visit.date}-${index}`} visit={visit} timeZone={today.data?.timezone} />
              ))}
            </tbody>
          </table>
        )}
        <div className="mt-4 flex gap-2">
          {pages.length > 1 ? (
            <Button type="button" variant="outline" onClick={() => setPages((all) => all.slice(0, -1))}>
              Newer
            </Button>
          ) : null}
          {data.next_before ? (
            <Button type="button" variant="outline" onClick={() => setPages((all) => [...all, data.next_before])}>
              Older
            </Button>
          ) : null}
        </div>
      </section>
    </>
  );
}

function VisitRow({ visit, timeZone }: { visit: PersonAppointment; timeZone: string | undefined }) {
  const when = visit.full && visit.start_time && timeZone ? formatInstantIn(visit.start_time, timeZone) : formatLongDate(visit.date);
  return (
    <tr className="border-t">
      <th scope="row" className="py-2 pr-3 text-left font-medium">{when}</th>
      <td className="py-2 pr-3">{visit.branch_name}</td>
      <td className="py-2 pr-3">{visit.department_name ?? "Not recorded"}</td>
      <td className="py-2 pr-3">{visit.full ? (visit.doctor_name ?? "Not recorded") : <span className="text-muted-foreground">Not shown</span>}</td>
      <td className="py-2">
        {visit.full ? (
          <span className="capitalize">{(visit.status ?? "").replaceAll("_", " ")}</span>
        ) : (
          <span className="text-muted-foreground">Other branch</span>
        )}
      </td>
    </tr>
  );
}
