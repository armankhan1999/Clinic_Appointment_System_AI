"use client";

import { ShieldCheck } from "lucide-react";
import { useState } from "react";

import { logout } from "@/lib/api/endpoints";
import { signInUrlFor } from "@/lib/sign-in-url";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";

export const needsFreshSignIn = (error: unknown): boolean => isApiError(error) && error.code === "STEP_UP_REQUIRED";

/** Shown in place of an error: nothing is wrong, the change only wants a recent sign-in. */
export function StepUpNotice() {
  const [leaving, setLeaving] = useState(false);
  const signInAgain = async () => {
    setLeaving(true);
    // The old session ends too, so a forgotten tab does not stay signed in. If that fails, go on anyway.
    await logout().catch(() => undefined);
    window.location.assign(signInUrlFor(window.location.pathname, "confirm"));
  };
  return (
    <div role="alert" className="flex gap-3 rounded-xl border border-l-4 border-l-primary bg-primary-soft p-3 text-body-sm">
      <ShieldCheck aria-hidden className="mt-0.5 size-5 shrink-0 text-primary-soft-foreground" />
      <div className="space-y-2">
        <p className="font-semibold">This change needs a fresh sign-in</p>
        <p>Nothing was changed. Sign in again with your work email, then repeat it within 5 minutes.</p>
        <Button size="sm" disabled={leaving} onClick={() => void signInAgain()}>
          Sign in again
        </Button>
      </div>
    </div>
  );
}
