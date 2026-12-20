"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, LogOut } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { PageHeader } from "@/components/page-header";
import { ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import { endAllMySessions, endMySession, getMySessions } from "@/lib/api/identity";
import { queryKeys } from "@/lib/query";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";

import { SessionList } from "./session-list";

export function MySessions() {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [confirming, setConfirming] = useState(false);
  const sessions = useQuery({ queryKey: queryKeys.mySessions, queryFn: ({ signal }) => getMySessions(signal) });

  const end = useMutation({
    mutationFn: endMySession,
    onSuccess: () => notify({ tone: "success", title: "Signed out there", description: "That browser needs to sign in again." }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.mySessions }),
  });
  const endAll = useMutation({
    mutationFn: endAllMySessions,
    onSuccess: () => {
      queryClient.clear();
      window.location.replace("/login");
    },
  });
  // Somebody else ended it first: the list reloads and shows so, which is what was wanted.
  const failed = end.error && !(isApiError(end.error) && end.error.status === 404) ? end.error : null;

  return (
    <>
      <PageHeader
        title="Where you're signed in"
        description="End a session you don't recognise, then ask your admin to reset your sign-in."
        actions={
          <Button variant="outline" onClick={() => setConfirming(true)}>
            <LogOut aria-hidden />
            Sign out everywhere
          </Button>
        }
      />
      <div className="space-y-4">
        <RefetchNotice query={sessions} what="your sessions" />
        <InlineError title="That session was not ended" error={failed} />
        {sessions.isPending ? (
          <LoadingState label="Loading your sessions" rows={2} />
        ) : sessions.isLoadingError ? (
          <ErrorState what="your sessions" error={sessions.error} onRetry={() => void sessions.refetch()} />
        ) : (
          <SessionList
            sessions={sessions.data.items}
            action={(session) =>
              session.current ? null : (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={end.isPending}
                  aria-label={`Sign out ${session.device ?? "unknown browser"}`}
                  onClick={() => end.mutate(session.id)}
                >
                  {end.isPending && end.variables === session.id ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
                  Sign out
                </Button>
              )
            }
          />
        )}
      </div>
      <ConfirmDialog
        open={confirming}
        onOpenChange={(open) => {
          setConfirming(open);
          if (!open) endAll.reset();
        }}
        title="Sign out everywhere?"
        description={<p>Every browser you use is signed out at once, this one included.</p>}
        confirmLabel="Sign out everywhere"
        pending={endAll.isPending || endAll.isSuccess}
        error={endAll.error}
        onConfirm={() => endAll.mutate()}
      />
    </>
  );
}
