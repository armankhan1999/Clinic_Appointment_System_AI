"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Plus, Search, ShieldPlus, Timer } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useId, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import { newIdempotencyKey, searchByMobile, type SearchResult } from "@/lib/api/family";
import { fieldMessages, getCases, getPayers, insuranceKeys, openCase, type CaseClock, type InsuranceCase } from "@/lib/api/insurance";
import { getBranches } from "@/lib/api/org";
import { can } from "@/lib/permissions";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { useWhen } from "@/features/payments/when";
import { Button } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { Label } from "@slotsense/ui/label";
import { Tabs, TabsList, TabsTrigger } from "@slotsense/ui/tabs";

import { SELECT_CLASS } from "./insurance-settings";

export const STATUS_LABELS: Record<string, string> = {
  collecting_documents: "Collecting documents",
  preauth_submitted: "Pre-authorisation requested",
  preauth_query: "Insurer query",
  preauth_approved: "Pre-authorisation approved",
  preauth_rejected: "Pre-authorisation rejected",
  enhancement_requested: "Enhancement requested",
  final_auth_requested: "Final authorisation requested",
  final_approved: "Final approved",
  discharged: "Discharged",
  settled: "Settled",
  closed: "Closed",
};

/** A clock in words, never colour alone (E20-S06-AC5). */
export function clockText(name: string, clock: CaseClock): string {
  const minutes = clock.elapsed_minutes;
  const spent = minutes >= 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes} min`;
  const limit = clock.limit_minutes / 60;
  if (clock.stopped_at === null) {
    return clock.over ? `${name}: over ${limit} hour${limit === 1 ? "" : "s"}, waiting ${spent}` : `${name}: waiting ${spent} of ${limit} h`;
  }
  return clock.over ? `${name}: took ${spent}, over ${limit} h` : `${name}: took ${spent}`;
}

export function ClockPills({ item }: { item: InsuranceCase }) {
  const clocks = [
    item.preauth_clock ? { label: clockText("Pre-authorisation", item.preauth_clock), over: item.preauth_clock.over } : null,
    item.discharge_clock ? { label: clockText("Final approval", item.discharge_clock), over: item.discharge_clock.over } : null,
  ].filter((each) => each !== null);
  if (clocks.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-2">
      {clocks.map((clock) => (
        <Pill key={clock.label} tone={clock.over ? "attention" : "neutral"} icon={Timer}>
          {clock.label}
        </Pill>
      ))}
    </div>
  );
}

export function CasesPage() {
  const [filter, setFilter] = useState<"open" | "all">("open");
  const [opening, setOpening] = useState(false);
  const cases = useInfiniteQuery({
    queryKey: insuranceKeys.cases(filter),
    queryFn: ({ pageParam, signal }) => getCases(filter, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    refetchInterval: 60_000, // the clocks move on by the minute
  });
  const items = cases.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <>
      <PageHeader
        title="Cashless insurance"
        description="Cases from documents to final approval, with the IRDAI clocks timed by the server."
        actions={
          opening ? null : (
            <Button onClick={() => setOpening(true)}>
              <Plus aria-hidden /> Open a case
            </Button>
          )
        }
      />
      <div className="space-y-4">
        {opening ? <OpenCaseForm onDone={() => setOpening(false)} /> : null}
        <Tabs value={filter} onValueChange={(value) => setFilter(value as "open" | "all")}>
          <TabsList aria-label="Show cases">
            <TabsTrigger value="open">Open</TabsTrigger>
            <TabsTrigger value="all">All</TabsTrigger>
          </TabsList>
        </Tabs>
        <RefetchNotice query={cases} what="insurance cases" />
        {cases.isPending ? (
          <LoadingState label="Loading insurance cases" rows={4} />
        ) : cases.isLoadingError ? (
          <ErrorState what="insurance cases" error={cases.error} onRetry={() => void cases.refetch()} />
        ) : items.length === 0 ? (
          <EmptyState icon={ShieldPlus} title="No cases here" description="Open a case when a patient is admitted on a cashless policy." />
        ) : (
          <ul className="space-y-3" aria-label="Insurance cases">
            {items.map((item) => (
              <li key={item.id} className="space-y-2 rounded-xl border bg-card p-4">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <Link href={`/insurance/${item.id}`} className="font-semibold underline-offset-4 hover:underline focus-visible:underline">
                    {item.reference} · {item.patient_name}
                  </Link>
                  <span className="text-body-sm">{STATUS_LABELS[item.status] ?? item.status}</span>
                </div>
                <p className="text-body-sm text-muted-foreground">
                  {item.payer_name} · {item.branch_name}
                  {item.is_emergency ? " · Emergency" : ""}
                  {item.policy_number_last4 ? ` · Policy ending ${item.policy_number_last4}` : ""}
                </p>
                <ClockPills item={item} />
              </li>
            ))}
          </ul>
        )}
        {cases.hasNextPage ? (
          <Button variant="outline" disabled={cases.isFetchingNextPage} onClick={() => void cases.fetchNextPage()}>
            {cases.isFetchingNextPage ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
            Show more
          </Button>
        ) : null}
      </div>
    </>
  );
}

type Person = { id: string; name: string };

function people(result: SearchResult): Person[] {
  return [
    ...result.families.flatMap((family) => family.members.map((m) => ({ id: m.person_id, name: m.full_name }))),
    ...result.unlinked.map((p) => ({ id: p.person_id, name: p.full_name })),
  ];
}

function OpenCaseForm({ onDone }: { onDone: () => void }) {
  const ids = useId();
  const router = useRouter();
  const notify = useToast();
  const queryClient = useQueryClient();
  const when = useWhen();
  const canSearch = can(useSession().data, "patients.search");
  const [key] = useState(newIdempotencyKey);
  const branches = useQuery({ queryKey: queryKeys.orgBranches, queryFn: ({ signal }) => getBranches(signal) });
  const payers = useQuery({ queryKey: insuranceKeys.payers, queryFn: ({ signal }) => getPayers(signal) });
  const [branch, setBranch] = useState("");
  const [payer, setPayer] = useState("");
  const [mobile, setMobile] = useState("");
  const [found, setFound] = useState<Person[] | null>(null);
  const [patient, setPatient] = useState("");
  const [admission, setAdmission] = useState("");
  const [policy, setPolicy] = useState("");
  const [emergency, setEmergency] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const search = useMutation({
    mutationFn: () => searchByMobile(mobile.trim(), branch || undefined),
    onSuccess: (result) => {
      const list = people(result);
      setFound(list);
      setPatient(list.length === 1 ? list[0].id : "");
    },
  });
  const open = useMutation({
    mutationFn: () =>
      openCase(
        {
          patient_id: patient,
          branch_id: branch,
          payer_id: payer,
          is_emergency: emergency,
          ...(admission.trim() ? { admission_ref: admission.trim() } : {}),
          ...(policy.trim() ? { policy_number: policy.trim() } : {}),
        },
        key,
      ),
    onSuccess: async (detail) => {
      await queryClient.invalidateQueries({ queryKey: insuranceKeys.casesAll });
      notify({ tone: "success", title: `Case ${detail.case.reference} opened`, description: `Opened ${when(detail.case.created_at)}.` });
      router.push(`/insurance/${detail.case.id}`);
    },
  });
  const fields = fieldMessages(open.error);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!branch || !payer || !patient) {
      setProblem("Choose the branch, the payer and the patient.");
      return;
    }
    setProblem(null);
    open.mutate();
  }

  const activePayers = payers.data?.filter((p) => p.status === "active") ?? [];
  const busy = open.isPending;
  return (
    <form onSubmit={submit} noValidate className="space-y-4 rounded-xl border border-primary/30 bg-card p-4" aria-labelledby={`${ids}-title`}>
      <h2 id={`${ids}-title`} className="text-title font-semibold">
        Open a cashless case
      </h2>
      {branches.isLoadingError ? <ErrorState what="branches" error={branches.error} onRetry={() => void branches.refetch()} /> : null}
      {payers.isLoadingError ? <ErrorState what="payers" error={payers.error} onRetry={() => void payers.refetch()} /> : null}
      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-branch`}>Branch</Label>
          <select id={`${ids}-branch`} className={SELECT_CLASS} value={branch} disabled={busy || branches.isPending} onChange={(e) => setBranch(e.target.value)}>
            <option value="">Choose a branch</option>
            {(branches.data?.items ?? []).map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-payer`}>Payer</Label>
          <select id={`${ids}-payer`} className={SELECT_CLASS} value={payer} disabled={busy || payers.isPending} onChange={(e) => setPayer(e.target.value)}>
            <option value="">Choose a payer</option>
            {activePayers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          {payers.isSuccess && activePayers.length === 0 ? (
            <p className="text-body-sm text-muted-foreground">No active payers. A finance manager adds them in Insurance settings.</p>
          ) : null}
        </div>
        {canSearch ? null : (
          <p className="text-body-sm md:col-span-2" role="note">
            Your roles do not include finding patients by mobile number. Ask your admin to add a role that can search
            patients (for example Front-desk executive at this branch) to open cases here.
          </p>
        )}
        <div className="space-y-1.5" hidden={!canSearch}>
          <Label htmlFor={`${ids}-mobile`}>Patient&apos;s mobile number</Label>
          <div className="flex gap-2">
            <Input id={`${ids}-mobile`} inputMode="tel" autoComplete="off" value={mobile} disabled={busy} onChange={(e) => setMobile(e.target.value)} />
            <Button type="button" variant="outline" disabled={busy || search.isPending || mobile.trim().length < 10} onClick={() => search.mutate()}>
              {search.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Search aria-hidden />}
              Find
            </Button>
          </div>
          <InlineError title="The search did not finish" error={search.error} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-patient`}>Patient</Label>
          <select id={`${ids}-patient`} className={SELECT_CLASS} value={patient} disabled={busy || !found?.length} onChange={(e) => setPatient(e.target.value)}>
            <option value="">{found === null ? "Find by mobile number first" : found.length === 0 ? "Nobody found on this number" : "Choose the patient"}</option>
            {(found ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          {fields.patient_id ? <p className="text-body-sm text-destructive">{fields.patient_id}</p> : null}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-admission`}>HIS admission number (optional)</Label>
          <Input id={`${ids}-admission`} maxLength={100} value={admission} disabled={busy} onChange={(e) => setAdmission(e.target.value)} />
          {fields.admission_ref ? <p className="text-body-sm text-destructive">{fields.admission_ref}</p> : null}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-policy`}>Policy number (optional)</Label>
          <Input id={`${ids}-policy`} maxLength={40} autoComplete="off" value={policy} disabled={busy} onChange={(e) => setPolicy(e.target.value)} />
          <p className="text-body-sm text-muted-foreground">Stored encrypted; screens show its last 4 characters only.</p>
          {fields.policy_number ? <p className="text-body-sm text-destructive">{fields.policy_number}</p> : null}
        </div>
        <label className="flex min-h-11 items-center gap-2 text-body-sm">
          <input type="checkbox" checked={emergency} disabled={busy} onChange={(e) => setEmergency(e.target.checked)} />
          Emergency admission: treatment never waits for documents or a deposit
        </label>
      </div>
      {problem ? (
        <p role="alert" className="text-body-sm text-destructive">
          {problem}
        </p>
      ) : null}
      <InlineError title="The case was not opened" error={open.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
          Open case
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
