import type { Tone } from "@/lib/story";

/** Product mark: three slot bars, the middle one booked, and the assistant's spark. Same drawing as the dashboard. */
export function BrandMark({ className = "size-9" }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={`grid shrink-0 place-items-center rounded-[10px] bg-[image:var(--gradient-brand)] text-white shadow-[0_6px_16px_-6px_rgb(105_60_244/0.7)] ${className}`}
    >
      <svg viewBox="0 0 24 24" className="size-[58%]" fill="currentColor">
        <rect x="3" y="4" width="13" height="3.2" rx="1.6" opacity="0.55" />
        <rect x="3" y="10.4" width="18" height="3.2" rx="1.6" />
        <rect x="3" y="16.8" width="9" height="3.2" rx="1.6" opacity="0.55" />
        <circle cx="19.5" cy="5.6" r="2.1" />
      </svg>
    </span>
  );
}

export function BrandWordmark({ tone = "light" }: { tone?: Tone }) {
  return (
    <span className="font-heading text-[1.0625rem] font-medium tracking-[-0.01em]">
      SlotSense <span className={tone === "dark" ? "text-lavender" : "text-violet-700"}>AI</span>
    </span>
  );
}
