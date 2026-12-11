/*
 * Illustration of a morning OPD board: four departments, six half-hour slots. It shows the product idea
 * (requests turning into booked slots) and holds no patient data. Always rendered inside an aria-hidden scene.
 */
export const BOARD_TIMES = ["09:00", "09:30", "10:00", "10:30", "11:00", "11:30"] as const;

type Cell = "booked" | "open" | "target";

const ROWS: readonly { department: string; cells: readonly Cell[] }[] = [
  { department: "Cardiology", cells: ["booked", "booked", "open", "target", "booked", "open"] },
  { department: "Orthopaedics", cells: ["open", "booked", "booked", "booked", "open", "booked"] },
  { department: "Paediatrics", cells: ["booked", "open", "open", "booked", "booked", "booked"] },
  { department: "Dermatology", cells: ["open", "open", "booked", "open", "booked", "open"] },
];

export function SlotBoard({ animateIn = false }: { animateIn?: boolean }) {
  return (
    <div className="grid grid-cols-[minmax(5.5rem,auto)_repeat(6,minmax(0,1fr))] gap-1.5 text-[0.6875rem] sm:gap-2 sm:text-[0.75rem]">
      <span />
      {BOARD_TIMES.map((time) => (
        <span key={time} className="pb-1 text-center text-mist/80 tabular">
          {time}
        </span>
      ))}
      {ROWS.map((row, r) => (
        <div key={row.department} className="contents">
          <span className="self-center truncate pr-2 text-mist">{row.department}</span>
          {row.cells.map((cell, c) => (
            <span
              key={`${row.department}-${BOARD_TIMES[c]}`}
              data-slot={cell === "target" ? "target" : undefined}
              style={animateIn ? ({ "--i": r * 6 + c } as React.CSSProperties) : undefined}
              className={`relative h-9 rounded-[9px] sm:h-10 ${animateIn ? "slot-pop" : ""} ${
                cell === "open" ? "border border-dashed border-white/20" : ""
              } ${cell === "booked" ? "bg-white/[0.13]" : ""} ${
                cell === "target" ? "border border-dashed border-white/25" : ""
              }`}
            >
              {cell === "target" ? (
                <span
                  data-slot-fill
                  className="absolute inset-[-1px] grid place-items-center rounded-[9px] bg-[image:var(--gradient-brand)] text-[0.625rem] font-medium text-white shadow-[0_10px_24px_-8px_rgb(195_96_179/0.85)] sm:text-[0.6875rem]"
                >
                  New
                </span>
              ) : null}
            </span>
          ))}
        </div>
      ))}
    </div>
  );
}
