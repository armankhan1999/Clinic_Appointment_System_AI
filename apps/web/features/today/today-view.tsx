"use client";

import { useQuery } from "@tanstack/react-query";
import { CalendarPlus, ChevronLeft, ChevronRight, RefreshCw, Stethoscope } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState, RefetchNotice } from "@/components/states";
import { Button } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { getDaySchedule } from "@/lib/api/endpoints";
import type { DaySchedule } from "@/lib/api/schemas";
import { useClinicToday } from "@/lib/clinic-today";
import { addDays, formatLongDate, isIsoDate } from "@/lib/dates";
import { LIVE_REFRESH_MS, queryKeys } from "@/lib/query";
import { useIsAdmin } from "@/lib/session";
import { cn } from "@slotsense/ui/utils";

import { AppointmentRow } from "./appointment-row";
import { AttentionPanel } from "./attention-panel";

function doctorInitials(name: string): string {
  const words = name.replace(/^dr\.?\s+/i, "").trim().split(/\s+/).filter(Boolean);
  return (words.length > 1 ? `${words[0][0]}${words[words.length - 1][0]}` : (words[0] ?? "?").slice(0, 2)).toUpperCase();
}

function DoctorDay({ doctor, isAdmin }: { doctor: DaySchedule["doctors"][number]; isAdmin: boolean }) {
  const active = doctor.appointments.filter((a) => a.status !== "cancelled").length;
  const headingId = `doctor-${doctor.doctor_id}`;
  return (
    <section
      aria-labelledby={headingId}
      className="overflow-hidden rounded-xl border bg-card shadow-[var(--shadow-panel)] transition-shadow duration-200 hover:shadow-[var(--shadow-raised)]"
    >
      <header className="flex flex-wrap items-center justify-between gap-3 border-b px-5 py-4">
        <div className="flex min-w-0 items-center gap-3">
          <span
            aria-hidden
            className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary-soft font-heading text-body-sm font-medium text-primary-soft-foreground"
          >
            {doctorInitials(doctor.name)}
          </span>
          <h2 id={headingId} className="min-w-0 text-title font-medium">
            {doctor.name}
            <span className="block font-sans text-body-sm font-normal text-muted-foreground">{doctor.specialty}</span>
          </h2>
        </div>
        <p className="rounded-full bg-muted px-3 py-1 text-caption font-medium text-muted-foreground tabular">
          {active} {active === 1 ? "appointment" : "appointments"}
          {doctor.appointments.length > active ? `, ${doctor.appointments.length - active} cancelled` : ""}
        </p>
      </header>
      {doctor.appointments.length === 0 ? (
        <p className="px-5 py-5 text-muted-foreground">No appointments on this day.</p>
      ) : (
        <ol className="divide-y">
          {doctor.appointments.map((appointment) => (
            <AppointmentRow key={appointment.id} appointment={appointment} isAdmin={isAdmin} />
          ))}
        </ol>
      )}
    </section>
  );
}

const SUMMARY = [
  { status: "booked", label: "Upcoming", tone: "text-status-booked", edge: "bg-status-booked-edge" },
  { status: "completed", label: "Seen", tone: "text-status-completed", edge: "bg-status-completed-edge" },
  { status: "no_show", label: "No-shows", tone: "text-status-no-show", edge: "bg-status-no-show-edge" },
  { status: "cancelled", label: "Cancellations", tone: "text-status-cancelled", edge: "bg-status-cancelled-edge" },
] as const;

/** Day totals across all doctors, computed from the loaded schedule (no extra request). */
function DaySummary({ doctors }: { doctors: DaySchedule["doctors"] }) {
  const counts = new Map<string, number>();
  for (const doctor of doctors) {
    for (const appointment of doctor.appointments) {
      counts.set(appointment.status, (counts.get(appointment.status) ?? 0) + 1);
    }
  }
  return (
    <dl aria-label="Day totals" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {SUMMARY.map((item) => (
        <div key={item.status} className="relative overflow-hidden rounded-xl border bg-card px-5 py-4 shadow-[var(--shadow-panel)]">
          <span aria-hidden className={cn("absolute inset-y-0 left-0 w-1", item.edge)} />
          <dt className="text-caption font-medium text-muted-foreground">{item.label}</dt>
          <dd className={cn("mt-1 font-heading text-[2rem] leading-none font-medium tracking-[-0.03em] tabular", item.tone)}>
            {counts.get(item.status) ?? 0}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function TodayView() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const isAdmin = useIsAdmin();
  const today = useClinicToday();
  const requested = searchParams.get("date");
  const date = requested && isIsoDate(requested) ? requested : today;

  const setDate = (next: string) => {
    if (!isIsoDate(next)) return;
    router.replace(next === today ? pathname : `${pathname}?date=${next}`, { scroll: false });
  };

  const schedule = useQuery({
    queryKey: queryKeys.schedule(date),
    queryFn: ({ signal }) => getDaySchedule(date, signal),
    refetchInterval: LIVE_REFRESH_MS,
  });

  const shownDate = schedule.data?.date ?? date;

  return (
    <>
      <PageHeader
        title={date === today ? "Today" : "Schedule"}
        description={<p className="text-title text-foreground">{formatLongDate(shownDate)}</p>}
        actions={
          <>
            <div role="group" aria-label="Choose the day" className="flex items-center gap-1">
              <Button variant="outline" size="icon" aria-label="Previous day" onClick={() => setDate(addDays(date, -1))}>
                <ChevronLeft aria-hidden />
              </Button>
              <Input
                type="date"
                aria-label="Day to show"
                className="w-[11.5rem]"
                value={date}
                onChange={(e) => setDate(e.target.value)}
              />
              <Button variant="outline" size="icon" aria-label="Next day" onClick={() => setDate(addDays(date, 1))}>
                <ChevronRight aria-hidden />
              </Button>
            </div>
            {date !== today ? (
              <Button variant="ghost" onClick={() => setDate(today)}>
                Back to today
              </Button>
            ) : null}
            <Button variant="outline" onClick={() => schedule.refetch()} disabled={schedule.isFetching}>
              <RefreshCw aria-hidden className={cn(schedule.isFetching && "animate-spin")} />
              Refresh
            </Button>
            <Button asChild>
              <Link href="/book">
                <CalendarPlus aria-hidden />
                Book appointment
              </Link>
            </Button>
          </>
        }
      />

      <div className="space-y-6">
        <AttentionPanel />

        <p className="text-caption text-muted-foreground">New bookings, including ones made through Telegram, appear automatically every 30 seconds.</p>

        <RefetchNotice query={schedule} what="the schedule" />

        {schedule.isPending ? (
          <LoadingState label="Loading the schedule" />
        ) : schedule.isLoadingError ? (
          <ErrorState what="the schedule" error={schedule.error} onRetry={() => schedule.refetch()} />
        ) : schedule.data.doctors.length === 0 ? (
          <EmptyState
            icon={Stethoscope}
            title="No doctors are working"
            description={
              isAdmin ? "Add a doctor or reactivate one under Doctors and hours." : "Ask the clinic admin to add the doctors' schedules."
            }
            action={
              isAdmin ? (
                <Button asChild variant="outline">
                  <Link href="/admin/doctors">Open Doctors and hours</Link>
                </Button>
              ) : null
            }
          />
        ) : (
          <div className="space-y-6">
            <DaySummary doctors={schedule.data.doctors} />
            {schedule.data.doctors.map((doctor) => (
              <DoctorDay key={doctor.doctor_id} doctor={doctor} isAdmin={isAdmin} />
            ))}
          </div>
        )}
      </div>
    </>
  );
}
