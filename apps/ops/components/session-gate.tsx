"use client";

import { toApiError } from "@slotsense/api-client/errors";
import { loginUrlFor } from "@slotsense/api-client/navigation";
import { Button } from "@slotsense/ui/button";
import { Skeleton } from "@slotsense/ui/skeleton";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

import { leaveTo } from "@/lib/leave";
import {
  fetchSession,
  setSessionChangedHandler,
  setSessionUserSource,
  setUnauthenticatedHandler,
  type OperatorSession,
} from "@/lib/ops-client";

const SESSION_KEY = ["session"];

/**
 * Renders console pages only after the operations API has confirmed the session. Anything else it can
 * answer, or no answer at all, keeps them closed: proxy.ts only checks that a cookie exists.
 */
export function SessionGate({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [ended, setEnded] = useState(false);
  const session = useQuery({
    queryKey: SESSION_KEY,
    queryFn: ({ signal }) => fetchSession(signal),
    staleTime: 60_000,
  });

  useEffect(() => {
    const leave = () => {
      setEnded(true);
      queryClient.clear();
    };
    const offUnauthenticated = setUnauthenticatedHandler(() => {
      leave();
      leaveTo(loginUrlFor(window.location.pathname + window.location.search));
    });
    const offSource = setSessionUserSource(
      () => queryClient.getQueryData<OperatorSession>(SESSION_KEY)?.csrf_token ?? null,
    );
    const offChanged = setSessionChangedHandler(() => {
      leave();
      window.location.reload();
    });
    return () => {
      offUnauthenticated();
      offSource();
      offChanged();
    };
  }, [queryClient]);

  if (ended) {
    return (
      <p role="status" className="p-8 text-muted-foreground">
        Your session has ended. Taking you to the sign-in page…
      </p>
    );
  }

  if (session.isPending) {
    return (
      <div role="status" className="mx-auto flex max-w-6xl flex-col gap-4 p-4 sm:p-8">
        <span className="sr-only">Checking your session</span>
        <Skeleton className="h-10 w-64 max-w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }

  if (session.data === undefined) {
    const { requestId } = toApiError(session.error);
    return (
      <main className="grid min-h-dvh place-items-center px-4 py-12">
        <div role="alert" className="flex max-w-md flex-col items-start gap-5">
          <CircleAlert aria-hidden className="size-8 text-destructive" />
          <div className="space-y-2">
            <h1 className="font-heading text-heading font-medium">We couldn&apos;t confirm your session</h1>
            <p className="text-muted-foreground">
              The operations server didn&apos;t confirm that you are signed in, so the console stays closed.
            </p>
            {requestId ? (
              <p className="text-caption text-muted-foreground">
                Support reference: <span className="tabular break-all select-all">{requestId}</span>
              </p>
            ) : null}
          </div>
          <div className="flex flex-wrap gap-3">
            <Button disabled={session.isFetching} onClick={() => session.refetch()}>
              <RefreshCw aria-hidden className={session.isFetching ? "animate-spin" : undefined} />
              Try again
            </Button>
            <Button asChild variant="outline">
              <Link href="/login">Go to the sign-in page</Link>
            </Button>
          </div>
        </div>
      </main>
    );
  }

  return children;
}
