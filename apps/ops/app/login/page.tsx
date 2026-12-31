import { BrandMark, BrandWordmark } from "@slotsense/ui/brand-mark";
import { Skeleton } from "@slotsense/ui/skeleton";
import type { Metadata } from "next";
import { Suspense } from "react";

import { LoginForm } from "@/components/sign-in/login-form";

export const metadata: Metadata = { title: "Operator sign-in" };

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
          <p className="max-w-sm text-body-sm leading-relaxed">
            You are signed out after 15 minutes without activity and 8 hours after signing in.
          </p>
        </div>

        <section
          aria-labelledby="sign-in-title"
          className="rounded-2xl border border-white/10 bg-card p-6 text-card-foreground shadow-[var(--shadow-overlay)] sm:p-8"
        >
          <h2 id="sign-in-title" className="mb-6 font-heading text-heading font-medium">
            Sign in with your operator account
          </h2>
          <Suspense fallback={<Skeleton className="h-56 w-full" />}>
            <LoginForm />
          </Suspense>
          <p className="mt-6 border-t pt-4 text-body-sm text-muted-foreground">
            Work at a hospital or clinic? Your dashboard has its own address. Ask your admin for it.
          </p>
        </section>
      </main>
    </div>
  );
}
