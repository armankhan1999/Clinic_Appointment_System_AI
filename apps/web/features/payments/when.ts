import { useClinicTimeZone } from "@/lib/clinic-today";
import { formatInstantIn, formatUtcTimestamp } from "@/lib/dates";

/** An instant on the hospital's clock once it is known, else in UTC, which says so. */
export function useWhen(): (isoInstant: string) => string {
  const zone = useClinicTimeZone();
  return (isoInstant) => (zone ? formatInstantIn(isoInstant, zone) : formatUtcTimestamp(isoInstant));
}
