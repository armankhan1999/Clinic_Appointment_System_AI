import type { ReactNode } from "react";

/** A chat line in an illustration. Times are 12-hour, as the assistant writes them to patients. */
export function Bubble({ from, children }: { from: "patient" | "assistant"; children: ReactNode }) {
  if (from === "patient") {
    return (
      <div data-chat-line className="flex justify-end">
        <p className="max-w-[85%] rounded-2xl rounded-br-md bg-white px-4 py-2.5 text-[0.8125rem] leading-snug text-navy shadow-[0_8px_20px_-12px_rgb(0_0_0/0.5)]">
          {children}
        </p>
      </div>
    );
  }
  return (
    <div data-chat-line className="flex items-end gap-2">
      <span
        aria-hidden
        className="mb-0.5 grid size-6 shrink-0 place-items-center rounded-full bg-[image:var(--gradient-brand)] text-[0.5625rem] font-semibold"
      >
        AI
      </span>
      <p className="max-w-[85%] rounded-2xl rounded-bl-md border border-white/10 bg-navy-800 px-4 py-2.5 text-[0.8125rem] leading-snug text-white">
        {children}
      </p>
    </div>
  );
}
