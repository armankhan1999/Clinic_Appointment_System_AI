"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleDashed, CircleX, Clock, FileSearch, LoaderCircle, ShieldCheck, TriangleAlert } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import { useServerNow } from "@/features/inbox/use-inbox";
import { StepUpNotice, needsFreshSignIn } from "@/features/staff/step-up";
import { apiRequestWithEtag } from "@/lib/api/staff-client";
import {
  RIGHTS_PAGE_SIZE,
  daysLeft,
  deadlineLabel,
  decideRightsRequest,
  getRightsRequest,
  getRightsRequests,
  rightsKeys,
  verifyRightsIdentity,
  type RightsDecision,
  type RightsRequest,
} from "@/lib/api/rights";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Checkbox } from "@slotsense/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@slotsense/ui/dialog";
import { Input } from "@slotsense/ui/input";
import { Label } from "@slotsense/ui/label";
import { Textarea } from "@slotsense/ui/textarea";
import { z } from "zod";

const KIND_LABEL: Record<string, string> = {
  access: "Copy of their data",
  correction: "Correction",
  erasure: "Erasure",
  grievance: "Grievance",
  nomination: "Nominee",
  withdrawal: "Consent withdrawal",
};
const CHANNEL_LABEL: Record<string, string> = {
  desk: "At the desk",
  email: "Email",
  phone: "Phone",
  post: "Post",
  web: "Patient app",
  whatsapp: "WhatsApp",
  telegram: "Telegram",
};
const STATUS: Record<string, { label: string; tone: "booked" | "completed" | "cancelled" | "attention" | "neutral" }> = {
  awaiting_verification: { label: "Identity not checked", tone: "attention" },
  verified: { label: "Ready to decide", tone: "booked" },
  in_progress: { label: "Export being prepared", tone: "neutral" },
  approved: { label: "Approved, erasure pending", tone: "neutral" },
  completed: { label: "Completed", tone: "completed" },
  rejected: { label: "Rejected", tone: "cancelled" },
  closed: { label: "Closed", tone: "completed" },
};
const EVENT_LABEL: Record<string, string> = {
  logged: "Logged",
  verified: "Identity checked",
  approved: "Approved",
  rejected: "Rejected",
  export_queued: "Export queued",
  export_ready: "Export ready",
  export_refused: "Export stopped",
  reminder: "Reminder sent",
  escalated: "Escalated",
};
const OPEN = new Set(["awaiting_verification", "verified", "in_progress", "approved"]);
const REASON_MAX = 1000;

const kindLabel = (kind: string) => KIND_LABEL[kind] ?? kind;
const when = (iso: string) => new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });

/** The DPO's rights desk (E02-S04-AC1 to AC6): every request with its 90-day clock on the server's time. */
export function RightsDesk() {
  const [openOnly, setOpenOnly] = useState(true);
  const [page, setPage] = useState(1);
  const [chosen, setChosen] = useState<string | null>(null);
  const toggleId = useId();
  const list = useQuery({
    queryKey: rightsKeys.list(openOnly, page),
    queryFn: ({ signal }) => getRightsRequests(openOnly, page, signal),
  });
  const now = useServerNow(list.data?.server_time, list.dataUpdatedAt);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Data rights requests"
        description="Requests to see, correct or erase personal data. Each must be answered within 90 days of arrival."
      />
      <div className="flex items-center gap-2">
        <Checkbox
          id={toggleId}
          checked={openOnly}
          onCheckedChange={(value) => {
            setOpenOnly(value === true);
            setPage(1);
          }}
        />
        <Label htmlFor={toggleId}>Open requests only</Label>
      </div>
      {list.isPending ? (
        <LoadingState label="Loading rights requests" rows={4} />
      ) : list.isLoadingError ? (
        <ErrorState what="the rights requests" error={list.error} onRetry={() => void list.refetch()} />
      ) : (
        <>
          <RefetchNotice query={list} what="the rights requests" />
          {list.data.items.length === 0 ? (
            <EmptyState
              icon={FileSearch}
              title={openOnly ? "No open requests" : "No requests yet"}
              description="Requests from the patient app, chat, email or the desk appear here with their deadline."
            />
          ) : (
            <div className="overflow-x-auto rounded-xl border bg-card">
              <table className="w-full text-left text-body-sm">
                <caption className="sr-only">Data rights requests, soonest deadline first</caption>
                <thead className="border-b text-caption text-muted-foreground">
                  <tr>
                    <th scope="col" className="px-4 py-3 font-medium">Reference</th>
                    <th scope="col" className="px-4 py-3 font-medium">Request</th>
                    <th scope="col" className="px-4 py-3 font-medium">Status</th>
                    <th scope="col" className="px-4 py-3 font-medium">Deadline</th>
                    <th scope="col" className="px-4 py-3 font-medium"><span className="sr-only">Open</span></th>
                  </tr>
                </thead>
                <tbody>
                  {list.data.items.map((item) => (
                    <tr key={item.id} className="border-b last:border-0">
                      <td className="px-4 py-3 font-mono">{item.reference}</td>
                      <td className="px-4 py-3">
                        <p className="font-medium">{kindLabel(item.kind)}</p>
                        <p className="text-muted-foreground">
                          {CHANNEL_LABEL[item.channel] ?? item.channel}, received {when(item.received_at)}
                        </p>
                      </td>
                      <td className="px-4 py-3"><RightsStatus status={item.status} /></td>
                      <td className="px-4 py-3"><Deadline request={item} now={now} /></td>
                      <td className="px-4 py-3 text-right">
                        <Button variant="outline" size="sm" aria-label={`Open ${item.reference}`} onClick={() => setChosen(item.id)}>
                          Open
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {list.data.total > RIGHTS_PAGE_SIZE ? (
            <nav aria-label="Pages" className="flex items-center justify-between text-body-sm">
              <Button variant="outline" size="sm" disabled={page === 1} onClick={() => setPage(page - 1)}>
                Previous
              </Button>
              <span>
                Page {page} of {Math.ceil(list.data.total / RIGHTS_PAGE_SIZE)}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={page * RIGHTS_PAGE_SIZE >= list.data.total}
                onClick={() => setPage(page + 1)}
              >
                Next
              </Button>
            </nav>
          ) : null}
        </>
      )}
      <Dialog open={chosen !== null} onOpenChange={(open) => (open ? null : setChosen(null))}>
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
          {chosen ? <RequestDetail id={chosen} now={now} onDone={() => setChosen(null)} /> : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}

function RightsStatus({ status }: { status: string }) {
  const shown = STATUS[status] ?? { label: status, tone: "neutral" as const };
  const icon = shown.tone === "cancelled" ? CircleX : shown.tone === "completed" ? CircleCheck : shown.tone === "attention" ? TriangleAlert : CircleDashed;
  return (
    <Pill tone={shown.tone} icon={icon}>
      {shown.label}
    </Pill>
  );
}

function Deadline({ request, now }: { request: RightsRequest; now: Date }) {
  if (!OPEN.has(request.status)) return <span className="text-muted-foreground">Answered</span>;
  const late = daysLeft(request.due_at, now) < 0;
  return (
    <span className={late ? "font-semibold text-destructive" : undefined}>
      <Clock aria-hidden className="mr-1 inline size-4 align-[-3px]" />
      {deadlineLabel(request.due_at, now)}
    </span>
  );
}

function RequestDetail({ id, now, onDone }: { id: string; now: Date; onDone: () => void }) {
  const one = useQuery({ queryKey: rightsKeys.one(id), queryFn: ({ signal }) => getRightsRequest(id, signal) });
  if (one.isPending) return <LoadingState label="Loading the request" rows={3} />;
  if (one.isLoadingError) return <ErrorState what="the request" error={one.error} onRetry={() => void one.refetch()} />;
  const request = one.data.data;
  const etag = one.data.etag ?? "";
  return (
    <div className="space-y-5">
      <DialogHeader>
        <DialogTitle>
          {kindLabel(request.kind)} <span className="font-mono text-muted-foreground">{request.reference}</span>
        </DialogTitle>
        <DialogDescription>
          {CHANNEL_LABEL[request.channel] ?? request.channel}, received {when(request.received_at)}. Due {when(request.due_at)}.
        </DialogDescription>
      </DialogHeader>
      <div className="flex flex-wrap items-center gap-3">
        <RightsStatus status={request.status} />
        <Deadline request={request} now={now} />
      </div>
      {request.status === "awaiting_verification" ? <VerifyIdentity request={request} etag={etag} /> : null}
      {request.status === "verified" ? <DecideForm request={request} etag={etag} onDone={onDone} /> : null}
      <section aria-labelledby={`${id}-history`} className="space-y-2">
        <h3 id={`${id}-history`} className="text-body font-semibold">History</h3>
        <ol className="space-y-1 text-body-sm">
          {request.events.map((event, index) => (
            <li key={`${event.created_at}-${index}`} className="flex gap-3">
              <span className="w-40 shrink-0 text-muted-foreground">{when(event.created_at)}</span>
              <span>{EVENT_LABEL[event.event] ?? event.event}</span>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}

const PROBLEM_TEXT: Record<string, string> = {
  not_signed_in: "The requester has not signed in to the patient app with a one-time code since the request was logged.",
  holder_not_named: "Several family accounts are linked to this person. Choose the one who made the request.",
  no_linked_holder: "No family account is linked to this person, so no sign-in can prove who asked.",
  link_ended: "The requester is no longer linked to this person, so they cannot act for them.",
  not_the_data_principal:
    "Only the person, or a parent or guardian of a child under 18, can ask for this person's data to be erased or copied. Refuse the request, or ask the person to make it from their own account.",
};

function reasonOf(error: unknown): string | undefined {
  return isApiError(error) && typeof error.details.reason === "string" ? error.details.reason : undefined;
}

function VerifyIdentity({ request, etag }: { request: RightsRequest; etag: string }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [holder, setHolder] = useState("");
  const pickId = useId();
  const choose = request.account_holder_id === null && request.linked_holders.length > 1;
  const verify = useMutation({
    mutationFn: () => verifyRightsIdentity(request.id, etag, choose ? holder || null : null),
    onSuccess: async () => {
      notify({ tone: "success", title: "Identity checked", description: "The request can now be decided." });
      await queryClient.invalidateQueries({ queryKey: rightsKeys.all });
    },
  });
  const known = PROBLEM_TEXT[reasonOf(verify.error) ?? ""];
  return (
    <section className="space-y-3 rounded-xl border bg-muted/40 p-4">
      <h3 className="flex items-center gap-2 text-body font-semibold">
        <ShieldCheck aria-hidden className="size-5 text-primary" /> Check who asked
      </h3>
      <p className="text-body-sm text-muted-foreground">
        Ask the requester to sign in to the patient app with the one-time code sent to their number, then record the
        check. Nothing is shared or changed before.
      </p>
      {choose ? (
        <div className="space-y-1">
          <Label htmlFor={pickId}>Who made the request</Label>
          <select
            id={pickId}
            value={holder}
            onChange={(event) => setHolder(event.target.value)}
            className="h-11 w-full rounded-md border bg-background px-3 text-body-sm"
          >
            <option value="">Choose a family account</option>
            {request.linked_holders.map((h) => (
              <option key={h.account_holder_id} value={h.account_holder_id}>
                {(h.name ?? "Unnamed account") + ` (${h.relationship})`}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      {known ? (
        <p role="alert" className="text-body-sm text-destructive">{known}</p>
      ) : verify.error ? (
        <InlineError error={verify.error} title="The check was not recorded" />
      ) : null}
      <Button disabled={verify.isPending || (choose && !holder)} onClick={() => verify.mutate()}>
        {verify.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
        Record the identity check
      </Button>
    </section>
  );
}

const personVersionSchema = z.object({ full_name: z.string(), date_of_birth: z.string().nullable() });

function versionOf(etag: string | null): number | null {
  const match = etag?.match(/^(?:W\/)?"(\d+)"$/);
  return match ? Number(match[1]) : null;
}

function DecideForm({ request, etag, onDone }: { request: RightsRequest; etag: string; onDone: () => void }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [decision, setDecision] = useState<"approved" | "rejected">("approved");
  const [reason, setReason] = useState("");
  const [fullName, setFullName] = useState("");
  const [born, setBorn] = useState("");
  const ids = { reason: useId(), name: useId(), born: useId(), decision: useId() };
  const correcting = request.kind === "correction" && decision === "approved";
  const needsReason = decision === "rejected" || request.kind === "correction";
  const person = useQuery({
    queryKey: ["rights", "person", request.person_id],
    queryFn: ({ signal }) => apiRequestWithEtag(`/persons/${encodeURIComponent(request.person_id ?? "")}`, personVersionSchema, { signal }),
    enabled: correcting && request.person_id !== null,
  });
  const decide = useMutation({
    mutationFn: () => {
      const body: RightsDecision = { decision, reason: reason.trim() || null, correction: null };
      if (correcting) {
        const version = versionOf(person.data?.etag ?? null);
        if (version === null) throw new Error("The person's record has not loaded.");
        body.correction = { person_version: version, full_name: fullName.trim() || null, date_of_birth: born || null };
      }
      return decideRightsRequest(request.id, etag, body);
    },
    onSuccess: async () => {
      notify({ tone: "success", title: decision === "approved" ? "Request approved" : "Request rejected" });
      await queryClient.invalidateQueries({ queryKey: rightsKeys.all });
      onDone();
    },
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    decide.mutate();
  };
  const known = PROBLEM_TEXT[reasonOf(decide.error) ?? ""];
  const missingCorrection = correcting && !fullName.trim() && !born;
  return (
    <form onSubmit={submit} className="space-y-4 rounded-xl border p-4" aria-labelledby={ids.decision}>
      <h3 id={ids.decision} className="text-body font-semibold">Decide</h3>
      <fieldset className="flex gap-4">
        <legend className="sr-only">Decision</legend>
        {(["approved", "rejected"] as const).map((value) => (
          <label key={value} className="flex min-h-11 items-center gap-2 text-body-sm">
            <input type="radio" name="decision" value={value} checked={decision === value} onChange={() => setDecision(value)} />
            {value === "approved" ? "Approve" : "Reject"}
          </label>
        ))}
      </fieldset>
      {correcting ? (
        <div className="grid gap-3 sm:grid-cols-2">
          {person.data ? (
            <p className="text-body-sm text-muted-foreground sm:col-span-2">
              On record: {person.data.data.full_name}
              {person.data.data.date_of_birth ? `, born ${person.data.data.date_of_birth}` : ""}
            </p>
          ) : person.isError ? (
            <InlineError error={person.error} title="The person's record did not load" className="sm:col-span-2" />
          ) : null}
          <div className="space-y-1">
            <Label htmlFor={ids.name}>Corrected full name</Label>
            <Input id={ids.name} value={fullName} maxLength={200} onChange={(event) => setFullName(event.target.value)} />
          </div>
          <div className="space-y-1">
            <Label htmlFor={ids.born}>Corrected date of birth</Label>
            <Input id={ids.born} type="date" value={born} onChange={(event) => setBorn(event.target.value)} />
          </div>
        </div>
      ) : null}
      <div className="space-y-1">
        <Label htmlFor={ids.reason}>{needsReason ? "Reason (sent to the requester with a rejection)" : "Note (optional)"}</Label>
        <Textarea
          id={ids.reason}
          value={reason}
          maxLength={REASON_MAX}
          required={needsReason}
          onChange={(event) => setReason(event.target.value)}
        />
        <p className="text-caption text-muted-foreground">
          {decision === "rejected"
            ? "The requester gets this reason with the DPO's contact and the Data Protection Board of India."
            : request.kind === "access"
              ? "Approving prepares a copy of the data this hospital holds about them."
              : "The reason stays on the request; it is never written to the activity log."}
        </p>
      </div>
      {needsFreshSignIn(decide.error) ? (
        <StepUpNotice />
      ) : known ? (
        <p role="alert" className="text-body-sm text-destructive">{known}</p>
      ) : decide.error ? (
        <InlineError error={decide.error} title="The decision was not saved" />
      ) : null}
      <Button type="submit" disabled={decide.isPending || (needsReason && !reason.trim()) || missingCorrection || (correcting && !person.data)}>
        {decide.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
        {decision === "approved" ? "Approve the request" : "Reject the request"}
      </Button>
    </form>
  );
}
