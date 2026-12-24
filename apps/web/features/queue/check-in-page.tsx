"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Search, Ticket, UserCheck } from "lucide-react";
import { useId, useRef, useState, type FormEvent } from "react";

import { EmptyState, ErrorState, InlineError, LoadingState, NotInPlanState } from "@/components/states";
import { useToast } from "@/components/toaster";
import { findPatientsByPhone, getDaySchedule, getDoctors } from "@/lib/api/endpoints";
import { arriveAppointment, getQueue, issueWalkInToken, type QueueToken } from "@/lib/api/queue";
import type { Appointment, Doctor, PatientRef } from "@/lib/api/schemas";
import { useClinicToday } from "@/lib/clinic-today";
import { FEATURES, hasFeature } from "@/lib/entitlements";
import { can } from "@/lib/permissions";
import { LIVE_REFRESH_MS, queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { Button } from "@slotsense/ui/button";
import { Checkbox } from "@slotsense/ui/checkbox";
import { Input } from "@slotsense/ui/input";
import { Label } from "@slotsense/ui/label";

import { DoctorQueue } from "./doctor-queue";
import { TokenMoves, TokenNotes } from "./token-moves";

const SELECT = "h-11 w-full rounded-md border bg-background px-3 text-body-sm";

/** Two identifiers, read back by the desk before any token is issued (E13-S01-AC4). */
function IdentifierChecks({ name, onChange }: { name: string; onChange: (confirmed: boolean) => void }) {
  const ids = useId();
  const [nameOk, setNameOk] = useState(false);
  const [birthOk, setBirthOk] = useState(false);
  const update = (nextName: boolean, nextBirth: boolean) => {
    setNameOk(nextName);
    setBirthOk(nextBirth);
    onChange(nextName && nextBirth);
  };
  return (
    <fieldset className="space-y-2">
      <legend className="text-body-sm font-medium">Confirm two identifiers</legend>
      <div className="flex items-center gap-3">
        <Checkbox id={`${ids}-name`} checked={nameOk} onCheckedChange={(on) => update(on === true, birthOk)} />
        <Label htmlFor={`${ids}-name`}>Full name matches: {name}</Label>
      </div>
      <div className="flex items-center gap-3">
        <Checkbox id={`${ids}-birth`} checked={birthOk} onCheckedChange={(on) => update(nameOk, on === true)} />
        <Label htmlFor={`${ids}-birth`}>Date of birth read back and matches</Label>
      </div>
    </fieldset>
  );
}

function useTokenIssued(branchId: string, doctorId: string) {
  const queryClient = useQueryClient();
  const notify = useToast();
  return (token: QueueToken) => {
    notify({ tone: "success", title: `Token ${token.label}`, description: "The patient is in the waiting list." });
    void queryClient.invalidateQueries({ queryKey: queryKeys.queue(branchId, doctorId) });
  };
}

/**
 * Mounted only while open, so its confirmation starts unticked every time the desk opens it and can never
 * carry over to another visit.
 */
function ArrivePanel({ visit, onIssued, onClose }: { visit: Appointment; onIssued: (token: QueueToken) => void; onClose: () => void }) {
  const [confirmed, setConfirmed] = useState(false);
  const arrive = useMutation({
    mutationFn: () => arriveAppointment(visit.id, confirmed),
    onSuccess: (token) => {
      onClose();
      onIssued(token);
    },
  });
  return (
    <div className="space-y-3">
      <IdentifierChecks name={visit.patient.full_name} onChange={setConfirmed} />
      {arrive.isError ? <InlineError error={arrive.error} title="Not checked in" /> : null}
      <div className="flex gap-2">
        <Button className="h-11" disabled={!confirmed || arrive.isPending} onClick={() => arrive.mutate()}>
          {arrive.isPending ? <LoaderCircle aria-hidden className="size-4 animate-spin" /> : null}
          Issue token
        </Button>
        <Button className="h-11" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function BookedRow({ visit, onIssued }: { visit: Appointment; onIssued: (token: QueueToken) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="space-y-3 rounded-lg border p-3">
      <div className="flex items-center justify-between gap-3">
        <div>
          <p className="font-medium">{visit.patient.full_name}</p>
          <p className="text-body-sm text-muted-foreground">
            {visit.time_label} · {visit.reference}
          </p>
        </div>
        {open ? null : (
          <Button className="h-11" variant="outline" onClick={() => setOpen(true)}>
            <UserCheck aria-hidden className="size-4" />
            Check in
          </Button>
        )}
      </div>
      {open ? <ArrivePanel visit={visit} onIssued={onIssued} onClose={() => setOpen(false)} /> : null}
    </li>
  );
}

function BookedToday({ doctorId, onIssued }: { doctorId: string; onIssued: (token: QueueToken) => void }) {
  const today = useClinicToday();
  const schedule = useQuery({ queryKey: queryKeys.schedule(today), queryFn: ({ signal }) => getDaySchedule(today, signal) });
  if (schedule.isPending) return <LoadingState label="Loading today's visits" rows={3} />;
  if (schedule.isError) return <ErrorState error={schedule.error} onRetry={() => void schedule.refetch()} what="today's visits" />;
  const visits = schedule.data.doctors.find((each) => each.doctor_id === doctorId)?.appointments.filter((each) => each.status === "booked") ?? [];
  if (visits.length === 0) return <EmptyState title="No booked visits left today" description="Walk-ins can still be given a token." />;
  return (
    <ul className="space-y-2">
      {visits.map((visit) => (
        <BookedRow key={visit.id} visit={visit} onIssued={onIssued} />
      ))}
    </ul>
  );
}

/**
 * The confirmation of one chosen patient: keyed by the patient, so choosing another starts unticked and a
 * confirmation never moves from one person to the next.
 */
function WalkInConfirm({
  patient,
  pending,
  error,
  onIssue,
  onCancel,
}: {
  patient: PatientRef;
  pending: boolean;
  error: unknown;
  onIssue: (confirmed: boolean) => void;
  onCancel: () => void;
}) {
  const [confirmed, setConfirmed] = useState(false);
  return (
    <div className="space-y-3 rounded-lg border p-3">
      <IdentifierChecks name={patient.full_name} onChange={setConfirmed} />
      {error ? <InlineError error={error} title="No token issued" /> : null}
      <div className="flex gap-2">
        <Button className="h-11" disabled={!confirmed || pending} onClick={() => onIssue(confirmed)}>
          {pending ? <LoaderCircle aria-hidden className="size-4 animate-spin" /> : <Ticket aria-hidden className="size-4" />}
          Issue walk-in token
        </Button>
        <Button className="h-11" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function WalkInForm({ branchId, doctorId, onIssued }: { branchId: string; doctorId: string; onIssued: (token: QueueToken) => void }) {
  const ids = useId();
  const [phone, setPhone] = useState("");
  const [patient, setPatient] = useState<PatientRef | null>(null);
  const attempt = useRef<string>(crypto.randomUUID());
  const lookup = useMutation({ mutationFn: (number: string) => findPatientsByPhone(number) });
  const issue = useMutation({
    mutationFn: ({ chosen, confirmed }: { chosen: PatientRef; confirmed: boolean }) =>
      issueWalkInToken({ patient_id: chosen.id, doctor_id: doctorId, branch_id: branchId, identifiers_confirmed: confirmed }, attempt.current),
    onSuccess: (token) => {
      attempt.current = crypto.randomUUID();
      setPatient(null);
      setPhone("");
      lookup.reset();
      onIssued(token);
    },
  });
  const search = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setPatient(null);
    issue.reset();
    if (phone.trim()) lookup.mutate(phone.trim());
  };
  return (
    <div className="space-y-3">
      <form className="flex items-end gap-2" onSubmit={search}>
        <div className="flex-1 space-y-1.5">
          <Label htmlFor={`${ids}-phone`}>Patient&apos;s mobile number</Label>
          <Input id={`${ids}-phone`} className="h-11" inputMode="tel" autoComplete="off" value={phone} onChange={(e) => setPhone(e.target.value)} />
        </div>
        <Button className="h-11" type="submit" variant="outline" disabled={lookup.isPending}>
          <Search aria-hidden className="size-4" />
          Find
        </Button>
      </form>
      {lookup.isError ? <InlineError error={lookup.error} title="Search failed" /> : null}
      {lookup.data && lookup.data.items.length === 0 ? (
        <p className="text-body-sm text-muted-foreground">No patient with this number. Register them first, then issue the token.</p>
      ) : null}
      {lookup.data && lookup.data.items.length > 0 && patient === null ? (
        <ul className="space-y-2" aria-label="Patients with this number">
          {lookup.data.items.map((each) => (
            <li key={each.id}>
              <Button className="h-11 w-full justify-start" variant="outline" onClick={() => setPatient(each)}>
                {each.full_name}
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
      {patient ? (
        <WalkInConfirm
          key={patient.id}
          patient={patient}
          pending={issue.isPending}
          error={issue.isError ? issue.error : null}
          onIssue={(confirmed) => issue.mutate({ chosen: patient, confirmed })}
          onCancel={() => {
            issue.reset();
            setPatient(null);
          }}
        />
      ) : null}
    </div>
  );
}

function WaitingList({ branchId, doctorId, movers }: { branchId: string; doctorId: string; movers: { doctors: Doctor[] } | null }) {
  const queue = useQuery({
    queryKey: queryKeys.queue(branchId, doctorId),
    queryFn: ({ signal }) => getQueue(branchId, doctorId, signal),
    refetchInterval: LIVE_REFRESH_MS,
  });
  if (queue.isPending) return <LoadingState label="Loading the waiting list" rows={4} />;
  if (queue.isError) return <ErrorState error={queue.error} onRetry={() => void queue.refetch()} what="the waiting list" />;
  if (queue.data.items.length === 0) return <EmptyState title="Nobody is waiting" />;
  return (
    <ol className="space-y-2" aria-label="Waiting, in call order">
      {queue.data.items.map((entry) => (
        <li key={entry.token.token_id} className="space-y-3 rounded-lg border p-3">
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="font-medium">
                {entry.position}. {entry.token.label}
              </p>
              <p className="text-body-sm text-muted-foreground">{entry.patient_name ?? "Name not shown"}</p>
              <TokenNotes token={entry.token} />
            </div>
            <span className="text-body-sm text-muted-foreground">{entry.token.kind === "walk_in" ? "Walk-in" : entry.token.kind === "priority" ? "Priority" : "Booked"}</span>
          </div>
          {movers ? <TokenMoves entry={entry} branchId={branchId} doctorId={doctorId} doctors={movers.doctors} /> : null}
        </li>
      ))}
    </ol>
  );
}

export function CheckInPage() {
  const ids = useId();
  const session = useSession();
  const doctors = useQuery({ queryKey: queryKeys.doctors("active"), queryFn: ({ signal }) => getDoctors({ active: true }, signal) });
  const branches = session.data?.branches ?? [];
  const [branchId, setBranchId] = useState("");
  const [doctorId, setDoctorId] = useState("");
  const branch = branchId || (branches.length === 1 ? branches[0].id : "");
  const issued = useTokenIssued(branch, doctorId);
  const canArrive = can(session.data, "appointments.arrive");
  const canRead = can(session.data, "queue.read");
  const canOperate = can(session.data, "queue.operate");
  const movers = can(session.data, "queue.prioritise") ? { doctors: doctors.data?.items ?? [] } : null;
  const header = (
    <header className="space-y-1">
      <h1 className="text-heading-lg font-semibold">OPD check-in</h1>
      <p className="text-body-sm text-muted-foreground">Check patients in at the desk. Each visit gets one token, however often it is checked in.</p>
    </header>
  );

  // Before any queue request: the plan decides (E05-S06-AC1), and the API refuses the queue calls too.
  if (session.data && !hasFeature(session.data, FEATURES.queue)) {
    return (
      <div className="space-y-6">
        {header}
        <NotInPlanState feature="OPD queue" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {header}
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-branch`}>Branch</Label>
          <select id={`${ids}-branch`} className={SELECT} value={branch} onChange={(e) => setBranchId(e.target.value)}>
            <option value="">Choose a branch</option>
            {branches.map((each) => (
              <option key={each.id} value={each.id}>
                {each.name}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-doctor`}>Doctor</Label>
          <select id={`${ids}-doctor`} className={SELECT} value={doctorId} disabled={!doctors.data} onChange={(e) => setDoctorId(e.target.value)}>
            <option value="">{doctors.isError ? "Doctors could not be loaded" : "Choose a doctor"}</option>
            {(doctors.data?.items ?? []).map((each) => (
              <option key={each.id} value={each.id}>
                {each.name} · {each.specialty}
              </option>
            ))}
          </select>
        </div>
      </div>
      {branch && doctorId ? (
        <div className="grid gap-6 lg:grid-cols-2">
          {canArrive ? (
            <section className="space-y-6" aria-labelledby={`${ids}-checkin`}>
              <h2 id={`${ids}-checkin`} className="text-heading-sm font-semibold">
                Booked today
              </h2>
              <BookedToday doctorId={doctorId} onIssued={issued} />
              <h2 className="text-heading-sm font-semibold">Walk-in</h2>
              <WalkInForm branchId={branch} doctorId={doctorId} onIssued={issued} />
            </section>
          ) : null}
          {canOperate && canRead ? (
            <section className="space-y-3" aria-labelledby={`${ids}-desk`}>
              <h2 id={`${ids}-desk`} className="text-heading-sm font-semibold">
                Doctor&apos;s queue
              </h2>
              <DoctorQueue key={`${branch}:${doctorId}`} branchId={branch} doctorId={doctorId} movers={movers} />
            </section>
          ) : canRead ? (
            <section className="space-y-3" aria-labelledby={`${ids}-waiting`}>
              <h2 id={`${ids}-waiting`} className="text-heading-sm font-semibold">
                Waiting
              </h2>
              <WaitingList branchId={branch} doctorId={doctorId} movers={movers} />
            </section>
          ) : null}
        </div>
      ) : (
        <EmptyState title="Choose a branch and a doctor" description="Their booked visits and waiting list appear here." />
      )}
    </div>
  );
}
