"use client";

import { LaptopMinimal, Smartphone } from "lucide-react";
import type { ReactNode } from "react";

import { Pill } from "@/components/status";
import type { OpenSession } from "@/lib/api/identity";
import { formatRelative } from "@/lib/dates";

const isPhone = (device: string | null) => device !== null && /Android|iPhone|iPad/.test(device);

/** The open sessions of one person: browser, sign-in and last activity. The place is not known, so not shown. */
export function SessionList({ sessions, action }: { sessions: OpenSession[]; action?: (session: OpenSession) => ReactNode }) {
  return (
    <ul className="divide-y rounded-xl border bg-card">
      {sessions.map((session) => {
        const Icon = isPhone(session.device) ? Smartphone : LaptopMinimal;
        return (
          <li key={session.id} className="flex flex-wrap items-center justify-between gap-3 p-4">
            <div className="flex min-w-0 items-start gap-3">
              <Icon aria-hidden className="mt-0.5 size-5 shrink-0 text-muted-foreground" />
              <div className="min-w-0 space-y-0.5">
                <p className="flex flex-wrap items-center gap-2 font-medium">
                  {session.device ?? "Unknown browser"}
                  {session.current ? <Pill tone="booked">This browser</Pill> : null}
                </p>
                <p className="text-body-sm text-muted-foreground">
                  Signed in {formatRelative(session.signed_in_at)}. Last used {formatRelative(session.last_seen_at)}.
                </p>
              </div>
            </div>
            {action?.(session)}
          </li>
        );
      })}
    </ul>
  );
}
