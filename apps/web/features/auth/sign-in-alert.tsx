import { CircleAlert, Info, LockKeyhole } from "lucide-react";

import { RequestReference } from "@/components/states";
import type { ApiError } from "@slotsense/api-client/errors";

import type { SignInMessage } from "./sign-in-messages";

const SUPPORT_URL = process.env.NEXT_PUBLIC_SUPPORT_URL;

export function SignInAlert({ message, error }: { message: SignInMessage; error: ApiError }) {
  const Icon = error.code === "ACCOUNT_LOCKED" ? LockKeyhole : CircleAlert;
  return (
    <div role="alert" className="flex gap-3 rounded-lg border border-l-4 border-l-destructive bg-card p-3">
      <Icon aria-hidden className="mt-0.5 size-5 shrink-0 text-destructive" />
      <div className="space-y-1">
        <p className="font-semibold">{message.title}</p>
        <p className="text-body-sm text-muted-foreground">{message.body}</p>
        {message.showReference ? <RequestReference requestId={error.requestId} /> : null}
        {error.code === "PROVIDER_UNAVAILABLE" && SUPPORT_URL ? (
          <a href={SUPPORT_URL} className="text-body-sm font-medium text-primary underline underline-offset-4">
            Contact support
          </a>
        ) : null}
      </div>
    </div>
  );
}

/** Why the person is here; no error, so it is announced politely. */
export function SignInNote({ title, body }: { title: string; body: string }) {
  return (
    <div role="status" className="flex gap-3 rounded-lg border border-l-4 border-l-primary bg-primary-soft p-3">
      <Info aria-hidden className="mt-0.5 size-5 shrink-0 text-primary-soft-foreground" />
      <div className="space-y-1">
        <p className="font-semibold">{title}</p>
        <p className="text-body-sm text-muted-foreground">{body}</p>
      </div>
    </div>
  );
}
