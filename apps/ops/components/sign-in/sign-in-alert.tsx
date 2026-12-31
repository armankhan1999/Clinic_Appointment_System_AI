import type { ApiError } from "@slotsense/api-client/errors";
import { CircleAlert, Info, LockKeyhole } from "lucide-react";

import type { SignInMessage } from "./sign-in-messages";

export function SignInAlert({ message, error }: { message: SignInMessage; error: ApiError }) {
  const Icon = error.code === "ACCOUNT_LOCKED" ? LockKeyhole : CircleAlert;
  return (
    <div role="alert" className="flex gap-3 rounded-lg border border-l-4 border-l-destructive bg-card p-3">
      <Icon aria-hidden className="mt-0.5 size-5 shrink-0 text-destructive" />
      <div className="min-w-0 space-y-1">
        <p className="font-semibold">{message.title}</p>
        <p className="text-body-sm text-muted-foreground">{message.body}</p>
        {message.showReference && error.requestId ? (
          <p className="text-caption text-muted-foreground">
            Support reference: <span className="tabular break-all select-all">{error.requestId}</span>
          </p>
        ) : null}
      </div>
    </div>
  );
}

/** Why the operator is back on the first step; no error, so it is announced politely. */
export function SignInNote({ title, body }: { title: string; body: string }) {
  return (
    <div role="status" className="flex gap-3 rounded-lg border border-l-4 border-l-primary bg-primary-soft p-3">
      <Info aria-hidden className="mt-0.5 size-5 shrink-0 text-primary-soft-foreground" />
      <div className="min-w-0 space-y-1">
        <p className="font-semibold">{title}</p>
        <p className="text-body-sm text-muted-foreground">{body}</p>
      </div>
    </div>
  );
}
