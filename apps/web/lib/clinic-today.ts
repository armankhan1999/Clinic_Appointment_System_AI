"use client";

import { useQuery } from "@tanstack/react-query";

import { getClinicToday } from "@/lib/api/endpoints";
import { todayIso } from "@/lib/dates";
import { queryKeys } from "@/lib/query";

const ONE_MINUTE_MS = 60_000;

/**
 * Today's date in the clinic's time zone, as the API reports it, so a PC set to another zone (or a wrong
 * clock) cannot shift the schedule, booking dates or the metrics week. The PC's date is used only until
 * the first answer arrives.
 */
function useClinicDay() {
  return useQuery({
    queryKey: queryKeys.clinicToday,
    queryFn: ({ signal }) => getClinicToday(signal),
    staleTime: ONE_MINUTE_MS,
    refetchInterval: 5 * ONE_MINUTE_MS, // picks up the new day shortly after midnight
  });
}

export function useClinicToday(): string {
  return useClinicDay().data?.date ?? todayIso();
}

/** The clinic's IANA time zone as the API reports it; null until the first answer. */
export function useClinicTimeZone(): string | null {
  return useClinicDay().data?.timezone ?? null;
}
