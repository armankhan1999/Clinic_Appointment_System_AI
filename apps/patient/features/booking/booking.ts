import { localePath, type Locale } from "@slotsense/i18n/locales";
import { z } from "zod";

/** A free time (`TimeOut` in clinic/scheduling/api/patient.py), in UTC with the branch's zone for display. */
export const timeSchema = z.object({
  branch_id: z.string(),
  branch_name: z.string(),
  start: z.iso.datetime({ offset: true }),
  end: z.iso.datetime({ offset: true }),
  time_zone: z.string(),
});

/** GET /api/patient/v1/availability?doctor=<slug> */
export const timesSchema = z.object({ doctor_name: z.string(), slots: z.array(timeSchema) });

/** POST /api/patient/v1/slot-holds (`HoldOut`): the time kept for the holder until `expires_at`, in server time. */
export const heldSchema = z.object({
  hold_id: z.string(),
  expires_at: z.iso.datetime({ offset: true }),
  server_time: z.iso.datetime({ offset: true }),
});

/** Whole seconds a hold has left at `serverNow`, never below 0. */
export function secondsLeft(expiresAt: number, serverNow: number): number {
  return Math.max(0, Math.ceil((expiresAt - serverNow) / 1000));
}

/** POST /api/patient/v1/appointments (`BookedOut`). */
export const bookedSchema = z.object({
  appointment_id: z.string(),
  reference: z.string(),
  status: z.string(),
  person_name: z.string(),
  doctor_name: z.string(),
  slot: timeSchema,
});

export type FreeTime = z.infer<typeof timeSchema>;

/** Where the booking stands, all of it in the address, so each step works without JavaScript and survives a reload. */
export interface Step {
  for?: string;
  doctor?: string;
  branch?: string;
  start?: string;
}

const SLUG = /^[a-z0-9-]{3,80}$/;
const ID = /^[0-9a-f-]{36}$/;

/** The parts of an address the steps accept; anything else is dropped, so a changed link starts that step again. */
export function readStep(params: Record<string, string | string[] | undefined>): Step {
  const text = (name: keyof Step) => (typeof params[name] === "string" ? params[name] : undefined);
  const step: Step = {};
  const person = text("for");
  if (person !== undefined && ID.test(person)) step.for = person;
  const doctor = text("doctor");
  if (doctor !== undefined && SLUG.test(doctor)) step.doctor = doctor;
  const branch = text("branch");
  const start = text("start");
  if (branch !== undefined && ID.test(branch) && start !== undefined && z.iso.datetime({ offset: true }).safeParse(start).success) {
    step.branch = branch;
    step.start = start;
  }
  return step;
}

export function stepHref(locale: Locale, step: Step): string {
  const query = new URLSearchParams(Object.entries(step).filter((entry): entry is [string, string] => entry[1] !== undefined));
  const text = query.toString();
  return `${localePath(locale, "/book")}${text === "" ? "" : `?${text}`}`;
}

const region = (locale: string) => `${locale}-IN`;

/** Free times by day on the clock of their branch, the order kept. */
export function byDay(slots: FreeTime[], locale: string): { day: string; label: string; slots: FreeTime[] }[] {
  const days = new Map<string, { day: string; label: string; slots: FreeTime[] }>();
  for (const slot of slots) {
    const day = new Intl.DateTimeFormat("en-CA", { timeZone: slot.time_zone }).format(new Date(slot.start));
    const entry = days.get(day) ?? {
      day,
      label: new Intl.DateTimeFormat(region(locale), { weekday: "long", day: "numeric", month: "short", timeZone: slot.time_zone }).format(
        new Date(slot.start),
      ),
      slots: [],
    };
    entry.slots.push(slot);
    days.set(day, entry);
  }
  return [...days.values()];
}

export function clockText(slot: FreeTime, locale: string): string {
  return new Intl.DateTimeFormat(region(locale), { hour: "numeric", minute: "2-digit", timeZone: slot.time_zone }).format(new Date(slot.start));
}
