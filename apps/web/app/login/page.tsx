import type { Metadata } from "next";
import { Suspense } from "react";

import { BrandMark, BrandWordmark } from "@/components/brand-mark";
import { SlotBoardArt } from "@/components/slot-board-art";
import { Skeleton } from "@/components/ui/skeleton";
import { LoginForm } from "@/features/auth/login-form";

export const metadata: Metadata = { title: "Sign in" };

export default function LoginPage() {
  return (
    <main className="grid min-h-dvh lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      <section
        aria-label="About SlotSense AI"
        className="relative hidden overflow-hidden bg-sidebar bg-[image:var(--login-glow)] px-12 py-10 text-sidebar-foreground lg:flex lg:flex-col lg:justify-between xl:px-16"
      >
        <div className="flex items-center gap-3">
          <BrandMark />
          <BrandWordmark />
        </div>

        <div className="max-w-xl space-y-10">
          <div className="space-y-5">
            <p className="font-heading text-[2.75rem] leading-[1.05] font-normal tracking-[-0.035em] text-white xl:text-[3.25rem]">
              Every request becomes a booked slot.
            </p>
            <p className="max-w-md text-body-sm leading-relaxed text-sidebar-foreground">
              The AI assistant books, moves and cancels appointments around the clock. Your desk sees the whole
              day here and steps in only where a person is needed.
            </p>
          </div>
          <SlotBoardArt />
        </div>

        <p className="text-caption text-sidebar-muted">For hospital and clinic staff only.</p>
      </section>

      <section className="flex items-center justify-center px-4 py-12 sm:px-8">
        <div className="w-full max-w-sm">
          <div className="mb-10 flex items-center gap-3 lg:hidden">
            <BrandMark />
            <BrandWordmark tone="dark" />
          </div>
          <div className="mb-8 space-y-2">
            <h1 className="font-heading text-[1.875rem] leading-tight font-medium tracking-[-0.025em]">
              Sign in to SlotSense AI
            </h1>
            <p className="text-body-sm text-muted-foreground">Use the staff account your admin gave you.</p>
          </div>
          <div className="rounded-2xl border bg-card p-6 shadow-[var(--shadow-raised)] sm:p-7">
            <Suspense fallback={<Skeleton className="h-64 w-full" />}>
              <LoginForm />
            </Suspense>
          </div>
          <p className="mt-6 text-caption text-muted-foreground">
            Forgot your password or locked out? Ask the clinic admin to unlock your account.
          </p>
        </div>
      </section>
    </main>
  );
}
