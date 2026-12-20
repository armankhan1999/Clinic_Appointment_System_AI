"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, LoaderCircle, LogOut, Mail, Power, UserPlus, Users } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState, RefetchNotice } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import {
  deactivateStaff,
  getRoles,
  getStaff,
  resetSecondFactor,
  type RoleOption,
  type StaffMember,
} from "@/lib/api/identity";
import type { Session } from "@/lib/api/schemas";
import { formatRelative } from "@/lib/dates";
import { can } from "@/lib/permissions";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { Button } from "@slotsense/ui/button";

import { InviteAgainDialog, InviteDialog } from "./invite-dialog";
import { placeName } from "./role-rules";
import { StaffSessionsDialog } from "./staff-sessions-dialog";
import { StepUpNotice, needsFreshSignIn } from "./step-up";

type Open =
  | { kind: "invite" }
  | { kind: "sessions" | "reset" | "deactivate" | "invite-again"; member: StaffMember }
  | null;

const roleName = (roles: RoleOption[] | undefined, code: string) => roles?.find((each) => each.code === code)?.name ?? code;

function MemberRow({
  session,
  roles,
  member,
  onOpen,
}: {
  session: Session;
  roles: RoleOption[] | undefined;
  member: StaffMember;
  onOpen: (open: Open) => void;
}) {
  const self = member.id === session.user.id;
  const mayManage = can(session, "staff.manage") && member.manageable && !self;
  const actions = [
    mayManage && { kind: "sessions" as const, label: "Sessions", icon: LogOut },
    mayManage && member.active && (member.invitation_open || member.mfa_factor === null)
      ? { kind: "invite-again" as const, label: "Invite again", icon: Mail }
      : null,
    mayManage && member.active && member.mfa_factor !== null && { kind: "reset" as const, label: "Reset sign-in", icon: KeyRound },
    mayManage && member.active && { kind: "deactivate" as const, label: "Switch off", icon: Power },
  ].filter((action) => !!action);

  return (
    <li className="flex flex-col gap-3 p-4 md:flex-row md:items-start md:justify-between">
      <div className="min-w-0 space-y-1.5">
        <p className="flex flex-wrap items-center gap-2 font-medium">
          {member.display_name}
          {self ? <Pill tone="neutral">You</Pill> : null}
          {!member.active ? <Pill tone="cancelled">Switched off</Pill> : null}
          {member.active && member.invitation_open ? <Pill tone="attention">Invited</Pill> : null}
        </p>
        <p className="text-body-sm break-all text-muted-foreground">{member.email ?? member.username ?? "No email yet"}</p>
        {member.roles.length > 0 ? (
          <ul aria-label={`Roles of ${member.display_name}`} className="flex flex-wrap gap-1.5">
            {member.roles.map((each) => (
              <li key={`${each.role}-${each.branch_id}-${each.department_id}`}>
                <Pill tone="booked">
                  {roleName(roles, each.role)} · {placeName(session, each)}
                </Pill>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-body-sm text-muted-foreground">No role</p>
        )}
        <p className="text-caption text-muted-foreground">
          {member.last_sign_in_at ? `Last signed in ${formatRelative(member.last_sign_in_at)}` : "Has not signed in yet"}
        </p>
      </div>
      {actions.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {actions.map((action) => (
            <Button
              key={action.kind}
              variant="outline"
              size="sm"
              aria-label={`${action.label}: ${member.display_name}`}
              onClick={() => onOpen({ kind: action.kind, member })}
            >
              <action.icon aria-hidden />
              {action.label}
            </Button>
          ))}
        </div>
      ) : null}
    </li>
  );
}

/** One account change behind a confirmation; a stale sign-in is explained rather than shown as an error. */
function AccountChange({
  member,
  kind,
  onClose,
}: {
  member: StaffMember;
  kind: "reset" | "deactivate";
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const change = useMutation({
    mutationFn: () => (kind === "reset" ? resetSecondFactor(member.id) : deactivateStaff(member.id)),
    onSuccess: () => {
      notify(
        kind === "reset"
          ? { tone: "success", title: "Sign-in reset", description: `${member.display_name} sets up the email code again.` }
          : { tone: "success", title: "Account switched off", description: `${member.display_name} can no longer sign in.` },
      );
      onClose();
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: queryKeys.staff }),
  });
  const stepUp = needsFreshSignIn(change.error);
  return (
    <ConfirmDialog
      open
      onOpenChange={(next) => (next ? undefined : onClose())}
      title={kind === "reset" ? `Reset ${member.display_name}'s sign-in?` : `Switch off ${member.display_name}?`}
      description={
        kind === "reset" ? (
          <p>They are signed out everywhere and set up the email code again at their next sign-in.</p>
        ) : (
          <p>Their roles end and they are signed out everywhere at once. Their past work stays in the records.</p>
        )
      }
      confirmLabel={kind === "reset" ? "Reset sign-in" : "Switch off"}
      destructive={kind === "deactivate"}
      pending={change.isPending}
      error={stepUp ? null : change.error}
      onConfirm={() => change.mutate()}
    >
      {stepUp ? <StepUpNotice /> : null}
    </ConfirmDialog>
  );
}

/** Staff and their roles by branch and department (P3-S05-T06, P3-S06-T04). */
export function StaffList() {
  const { data: session } = useSession();
  const [open, setOpen] = useState<Open>(null);
  const roles = useQuery({ queryKey: queryKeys.roles, queryFn: ({ signal }) => getRoles(signal) });
  const staff = useInfiniteQuery({
    queryKey: queryKeys.staff,
    queryFn: ({ pageParam, signal }) => getStaff(pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
  });
  if (!session) return null;

  const members = staff.data?.pages.flatMap((page) => page.items) ?? [];
  const mayInvite = can(session, "staff.manage") && (roles.data?.items.some((each) => each.grantable) ?? false);
  const close = () => setOpen(null);

  return (
    <>
      <PageHeader
        title="Staff and roles"
        description="Who works where, and what each person may do there."
        actions={
          mayInvite ? (
            <Button onClick={() => setOpen({ kind: "invite" })}>
              <UserPlus aria-hidden />
              Invite someone
            </Button>
          ) : null
        }
      />
      <div className="space-y-4">
        <RefetchNotice query={staff} what="the staff list" />
        {staff.isPending ? (
          <LoadingState label="Loading staff" />
        ) : staff.isLoadingError ? (
          <ErrorState what="the staff list" error={staff.error} onRetry={() => void staff.refetch()} />
        ) : members.length === 0 ? (
          <EmptyState icon={Users} title="Nobody here yet" description="People you invite appear here." />
        ) : (
          <ul aria-label="Staff" className="divide-y rounded-xl border bg-card">
            {members.map((member) => (
              <MemberRow key={member.id} session={session} roles={roles.data?.items} member={member} onOpen={setOpen} />
            ))}
          </ul>
        )}
        {staff.hasNextPage ? (
          <Button variant="outline" disabled={staff.isFetchingNextPage} onClick={() => void staff.fetchNextPage()}>
            {staff.isFetchingNextPage ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
            Show more
          </Button>
        ) : null}
      </div>
      {open?.kind === "invite" && roles.data ? <InviteDialog session={session} roles={roles.data.items} onClose={close} /> : null}
      {open?.kind === "sessions" ? <StaffSessionsDialog member={open.member} onClose={close} /> : null}
      {open?.kind === "invite-again" ? <InviteAgainDialog member={open.member} onClose={close} /> : null}
      {open?.kind === "reset" || open?.kind === "deactivate" ? (
        <AccountChange member={open.member} kind={open.kind} onClose={close} />
      ) : null}
    </>
  );
}
