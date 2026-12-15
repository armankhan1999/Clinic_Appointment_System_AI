import { cn } from "@slotsense/ui/utils";

/*
 * Decorative "day board" for the sign-in panel: a morning of 30-minute slots across three doctors.
 * It shows the product idea (requests becoming booked slots) and holds no patient data. aria-hidden.
 */
const TIMES = ["09:00", "09:30", "10:00", "10:30", "11:00", "11:30"] as const;
type Slot = "open" | "booked" | "new";
const ROWS: { label: string; slots: Slot[] }[] = [
  { label: "Cardiology", slots: ["booked", "booked", "open", "new", "booked", "open"] },
  { label: "Orthopaedics", slots: ["open", "booked", "booked", "booked", "open", "new"] },
  { label: "Paediatrics", slots: ["booked", "new", "open", "booked", "booked", "booked"] },
];

export function SlotBoardArt({ className }: { className?: string }) {
  return (
    <div
      aria-hidden
      className={cn(
        "rounded-3xl border border-white/10 bg-white/[0.04] p-5 shadow-[0_40px_80px_-40px_rgb(0_0_0/0.6)] backdrop-blur-sm",
        className,
      )}
    >
      <div className="mb-4 flex items-center justify-between text-caption text-sidebar-muted">
        <span className="font-medium text-white">A morning at the desk</span>
        <span className="flex items-center gap-2">
          <span className="size-2 rounded-full bg-[linear-gradient(135deg,var(--violet-600),var(--orchid-500))]" />
          Booked by the assistant
        </span>
      </div>
      <div className="grid grid-cols-[6.5rem_repeat(6,minmax(0,1fr))] gap-1.5 text-[0.6875rem]">
        <span />
        {TIMES.map((t) => (
          <span key={t} className="text-center text-sidebar-muted tabular">
            {t}
          </span>
        ))}
        {ROWS.map((row, r) => (
          <div key={row.label} className="contents">
            <span className="self-center truncate pr-2 text-sidebar-foreground">{row.label}</span>
            {row.slots.map((slot, i) => (
              <span
                key={`${row.label}-${TIMES[i]}`}
                style={{ animationDelay: `${(r * 6 + i) * 90}ms` }}
                className={cn(
                  "h-8 rounded-[8px] motion-safe:animate-in motion-safe:fade-in-0 motion-safe:zoom-in-95 motion-safe:duration-500 motion-safe:[animation-fill-mode:both]",
                  slot === "open" && "border border-dashed border-white/15",
                  slot === "booked" && "bg-white/[0.12]",
                  slot === "new" &&
                    "bg-[linear-gradient(135deg,var(--violet-600),var(--orchid-500))] shadow-[0_8px_20px_-8px_rgb(195_96_179/0.8)]",
                )}
              />
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}
