import { BrandMark, BrandWordmark } from "@slotsense/ui/brand-mark";
import { LockKeyhole } from "lucide-react";
import type { Metadata } from "next";

export const metadata: Metadata = { title: "Operator sign-in" };

// The sign-in form arrives with the operator sign-in API (P3-S08-T03). Until then the page says so.
export default function LoginPage() {
  return (
    <div className="flex min-h-dvh flex-col bg-sidebar bg-[image:var(--login-glow)] text-sidebar-foreground">
      <header className="mx-auto flex w-full max-w-5xl items-center gap-3 px-4 py-6 sm:px-8 sm:py-10">
        <BrandMark />
        <BrandWordmark />
      </header>

      <main className="mx-auto grid w-full max-w-5xl flex-1 content-center gap-10 px-4 pb-16 sm:px-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)] lg:items-center lg:gap-16 lg:pb-28">
        <div className="space-y-4">
          <h1 className="font-heading text-[2.25rem] leading-[1.05] font-normal tracking-[-0.035em] text-white sm:text-[3rem]">
            Operator sign-in
          </h1>
          <p className="max-w-sm text-body-sm leading-relaxed">
            The operations console is for the people who run SlotSense AI, not for hospital or clinic staff.
          </p>
        </div>

        <section
          aria-labelledby="availability"
          className="rounded-2xl border border-white/10 bg-card p-6 text-card-foreground shadow-[var(--shadow-overlay)] sm:p-8"
        >
          <LockKeyhole aria-hidden className="size-6 text-violet" />
          <h2 id="availability" className="mt-4 font-heading text-heading font-medium">
            Sign-in isn&apos;t available in this release
          </h2>
          <p className="mt-2 text-muted-foreground">
            The console stays closed for everyone until operator accounts are set up.
          </p>
          <p className="mt-6 border-t pt-4 text-body-sm text-muted-foreground">
            Work at a hospital or clinic? Your dashboard has its own address. Ask your admin for it.
          </p>
        </section>
      </main>
    </div>
  );
}
