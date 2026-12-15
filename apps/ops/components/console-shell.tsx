"use client";

import { isApiError } from "@slotsense/api-client/errors";
import { BrandMark, BrandWordmark } from "@slotsense/ui/brand-mark";
import { Button } from "@slotsense/ui/button";
import { useMutation } from "@tanstack/react-query";
import { LoaderCircle, LogOut } from "lucide-react";
import type { ReactNode } from "react";

import { leaveTo } from "@/lib/leave";
import { apiRequestNoContent } from "@/lib/ops-client";

async function endSession(): Promise<void> {
  try {
    await apiRequestNoContent("/auth/logout", { method: "POST", redirectOn401: false });
  } catch (error) {
    // 401 means the session had already ended, which is what signing out wants anyway.
    if (!(isApiError(error) && error.status === 401)) throw error;
  }
}

export function ConsoleShell({ children }: { children: ReactNode }) {
  const signOut = useMutation({ mutationFn: endSession, onSuccess: () => leaveTo("/login") });

  return (
    <div className="min-h-dvh">
      <a
        href="#main"
        className="sr-only z-50 rounded-md bg-card focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:px-4 focus:py-2"
      >
        Skip to content
      </a>

      <header className="bg-sidebar bg-[image:var(--sidebar-glow)] text-sidebar-foreground">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3 sm:px-8">
          <div className="flex items-center gap-3">
            <BrandMark />
            <div className="space-y-1">
              <BrandWordmark className="block" />
              <p className="text-caption leading-none text-sidebar-foreground">Operations console</p>
            </div>
          </div>
          <Button
            variant="ghost"
            className="text-sidebar-foreground hover:bg-white/[0.06] hover:text-white focus-visible:outline-sidebar-ring"
            disabled={signOut.isPending}
            onClick={() => signOut.mutate()}
          >
            {signOut.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <LogOut aria-hidden />}
            Sign out
          </Button>
        </div>
      </header>

      <main id="main" tabIndex={-1} className="mx-auto max-w-6xl px-4 py-8 outline-none sm:px-8 sm:py-12">
        {signOut.isError ? (
          <div role="alert" className="mb-8 rounded-xl border border-l-4 border-l-destructive bg-card p-4 text-body-sm">
            <p className="font-medium">We couldn&apos;t confirm that you were signed out</p>
            <p className="text-muted-foreground">Check the connection and try again before you leave this computer.</p>
          </div>
        ) : null}
        {children}
      </main>
    </div>
  );
}
