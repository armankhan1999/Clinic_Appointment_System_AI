import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import type { ReactNode } from "react";

import { ConsoleShell } from "@/components/console-shell";
import { SessionGate } from "@/components/session-gate";
import { SESSION_COOKIE } from "@/lib/session-cookie";

/** Every console page lives in this group. The cookie is checked again here, so one mistake in proxy.ts opens nothing. */
export default async function ConsoleLayout({ children }: { children: ReactNode }) {
  if (!(await cookies()).get(SESSION_COOKIE)?.value) redirect("/login");

  return (
    <SessionGate>
      <ConsoleShell>{children}</ConsoleShell>
    </SessionGate>
  );
}
