"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, LogOut } from "lucide-react";

import { EmptyState, ErrorState, InlineError, LoadingState } from "@/components/states";
import { useToast } from "@/components/toaster";
import { SessionList } from "@/features/account/session-list";
import { endStaffSessions, getStaffSessions, type StaffMember } from "@/lib/api/identity";
import { queryKeys } from "@/lib/query";
import { Button } from "@slotsense/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@slotsense/ui/dialog";

/** Where a colleague is signed in, and signing them out everywhere (P3-S06 AC1, AC2). */
export function StaffSessionsDialog({ member, onClose }: { member: StaffMember; onClose: () => void }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const sessions = useQuery({
    queryKey: queryKeys.staffSessions(member.id),
    queryFn: ({ signal }) => getStaffSessions(member.id, signal),
  });
  const endAll = useMutation({
    mutationFn: () => endStaffSessions(member.id),
    onSuccess: () => {
      notify({ tone: "success", title: "Signed out everywhere", description: `${member.display_name} has to sign in again.` });
      onClose();
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.staffSessions(member.id) }),
  });
  const open = sessions.data?.items ?? [];

  return (
    <Dialog open onOpenChange={(next) => (next ? undefined : onClose())}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Where {member.display_name} is signed in</DialogTitle>
          <DialogDescription>Sign them out if a device was lost or they should not be working now.</DialogDescription>
        </DialogHeader>
        {sessions.isPending ? (
          <LoadingState label="Loading sessions" rows={2} />
        ) : sessions.isLoadingError ? (
          <ErrorState what="the sessions" error={sessions.error} onRetry={() => void sessions.refetch()} />
        ) : open.length === 0 ? (
          <EmptyState icon={LogOut} title="Not signed in anywhere" />
        ) : (
          <SessionList sessions={open} />
        )}
        <InlineError title="They were not signed out" error={endAll.error} />
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Close
          </Button>
          <Button variant="destructive" disabled={open.length === 0 || endAll.isPending} onClick={() => endAll.mutate()}>
            {endAll.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <LogOut aria-hidden />}
            Sign out everywhere
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
