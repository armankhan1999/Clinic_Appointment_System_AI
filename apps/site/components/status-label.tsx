export type Availability = "live" | "roadmap";

const COPY: Record<Availability, string> = { live: "Live", roadmap: "Roadmap" };

/**
 * Every capability on the site says whether it ships today ("Live") or is planned ("Roadmap").
 * The word carries the meaning; colour only repeats it.
 */
export function StatusLabel({ status }: { status: Availability }) {
  return (
    <span
      data-status={status}
      className={
        status === "live"
          ? "inline-flex items-center gap-1.5 rounded-full bg-live-soft px-2.5 py-0.5 text-[0.75rem] font-medium text-teal-700 on-dark:bg-teal/15 on-dark:text-teal"
          : "inline-flex items-center gap-1.5 rounded-full bg-violet-soft px-2.5 py-0.5 text-[0.75rem] font-medium text-violet-700 on-dark:bg-lavender/15 on-dark:text-lavender"
      }
    >
      <span
        aria-hidden
        className={status === "live" ? "size-1.5 rounded-full bg-current" : "size-1.5 rounded-full border border-current"}
      />
      {COPY[status]}
    </span>
  );
}
