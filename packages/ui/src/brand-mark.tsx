import { cn } from "./utils";

/**
 * SlotSense AI mark: three appointment slots, the middle one booked, with the AI spark beside it.
 * Decorative only; the product name is always rendered as text next to it.
 */
export function BrandMark({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={cn(
        "grid size-9 shrink-0 place-items-center rounded-[10px] bg-[linear-gradient(135deg,var(--violet-600),var(--orchid-500))] shadow-[0_6px_16px_-6px_rgb(105_60_244/0.6)]",
        className,
      )}
    >
      <svg viewBox="0 0 20 20" className="size-5 text-white" fill="currentColor">
        <rect x="3" y="3.5" width="14" height="3" rx="1.5" opacity="0.5" />
        <rect x="3" y="8.5" width="9" height="3" rx="1.5" />
        <circle cx="15.25" cy="10" r="1.75" />
        <rect x="3" y="13.5" width="11" height="3" rx="1.5" opacity="0.5" />
      </svg>
    </span>
  );
}

/** The product name as text. The space is a real character, so screen readers and copy and paste get "SlotSense AI". */
export function BrandWordmark({ tone = "light", className }: { tone?: "light" | "dark"; className?: string }) {
  return (
    <span
      className={cn(
        "font-heading text-[1.1875rem] leading-none font-medium tracking-[-0.02em] whitespace-nowrap",
        tone === "light" ? "text-white" : "text-navy",
        className,
      )}
    >
      SlotSense <span className={tone === "light" ? "text-lavender" : "text-violet"}>AI</span>
    </span>
  );
}
