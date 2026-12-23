"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Plus, Trash2 } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import { getPaymentRules, savePaymentRules, type PaymentRules, type RefundTier } from "@/lib/api/payments";
import { queryKeys } from "@/lib/query";
import { Button } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { Label } from "@slotsense/ui/label";
import { Switch } from "@slotsense/ui/switch";

type Draft = {
  hold: string;
  qr: string;
  fallback: "pay_at_counter" | "pause";
  tiers: { hours: string; percent: string }[];
  departments: Record<string, { pay: boolean; hold: string }>;
};

const keyOf = (branchId: string, departmentId: string) => `${branchId}:${departmentId}`;
const MAX_MINUTES = 24 * 60;

function draftOf(rules: PaymentRules): Draft {
  return {
    hold: String(rules.rules.hold_minutes),
    qr: String(rules.rules.counter_qr_minutes),
    fallback: rules.rules.fallback,
    tiers: rules.rules.refund_tiers.map((tier) => ({ hours: String(tier.min_hours_before), percent: String(tier.percent) })),
    departments: Object.fromEntries(
      rules.departments.map((d) => [keyOf(d.branch_id, d.department_id), { pay: d.pay_to_confirm, hold: d.hold_minutes === null ? "" : String(d.hold_minutes) }]),
    ),
  };
}

const whole = (text: string, min: number, max: number): number | null => {
  if (!/^\d+$/.test(text.trim())) return null;
  const value = Number(text);
  return value >= min && value <= max ? value : null;
};

export function RulesSection({ manage }: { manage: boolean }) {
  const rules = useQuery({ queryKey: queryKeys.paymentRules, queryFn: ({ signal }) => getPaymentRules(signal) });
  return (
    <section aria-label="Payment rules" className="space-y-4 rounded-xl border bg-card p-4">
      <RefetchNotice query={rules} what="your payment rules" />
      {rules.isPending ? (
        <LoadingState label="Loading your payment rules" rows={3} />
      ) : rules.isLoadingError ? (
        <ErrorState what="your payment rules" error={rules.error} onRetry={() => void rules.refetch()} />
      ) : (
        // A fresh form for each saved version, so a reload never mixes old and new values.
        <RulesForm key={rules.data.version} rules={rules.data} manage={manage} />
      )}
    </section>
  );
}

function RulesForm({ rules, manage }: { rules: PaymentRules; manage: boolean }) {
  const ids = useId();
  const notify = useToast();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<Draft>(() => draftOf(rules));
  const [problem, setProblem] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (change: Parameters<typeof savePaymentRules>[0]) => savePaymentRules(change, rules.version),
    onSuccess: (saved) => {
      queryClient.setQueryData(queryKeys.paymentRules, saved);
      notify({ tone: "success", title: "Payment rules saved", description: "New bookings follow them now; earlier bookings keep theirs." });
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    const hold = whole(draft.hold, 1, MAX_MINUTES);
    const qr = whole(draft.qr, 1, MAX_MINUTES);
    const tiers: RefundTier[] = [];
    for (const tier of draft.tiers) {
      const hours = whole(tier.hours, 0, 24 * 365);
      const percent = whole(tier.percent, 0, 100);
      if (hours === null || percent === null) {
        setProblem("Each refund rule needs whole hours and a percentage from 0 to 100.");
        return;
      }
      tiers.push({ min_hours_before: hours, percent });
    }
    if (hold === null || qr === null) {
      setProblem(`Hold and QR times are whole minutes from 1 to ${MAX_MINUTES}.`);
      return;
    }
    const departments = [];
    for (const d of rules.departments) {
      const entry = draft.departments[keyOf(d.branch_id, d.department_id)];
      const own = entry.hold.trim() === "" ? null : whole(entry.hold, 1, MAX_MINUTES);
      if (entry.hold.trim() !== "" && own === null) {
        setProblem(`${d.department_name} at ${d.branch_name}: the hold is whole minutes from 1 to ${MAX_MINUTES}, or empty for the hospital's.`);
        return;
      }
      departments.push({ branch_id: d.branch_id, department_id: d.department_id, pay_to_confirm: entry.pay, hold_minutes: own });
    }
    setProblem(null);
    save.mutate({ hold_minutes: hold, refund_tiers: tiers, fallback_mode: draft.fallback, counter_qr_expiry_minutes: qr, departments });
  }

  const disabled = !manage || save.isPending;
  return (
    <form onSubmit={submit} className="space-y-6" aria-describedby={problem ? `${ids}-problem` : undefined}>
      <div className="space-y-1">
        <h2 className="text-title font-semibold">Payment rules</h2>
        <p className="text-body-sm text-muted-foreground">
          {manage ? "Changes apply to new bookings at once." : "You can see these rules; a finance admin changes them."}
        </p>
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-hold`}>Hold a slot for payment (minutes)</Label>
          <Input id={`${ids}-hold`} inputMode="numeric" value={draft.hold} disabled={disabled} onChange={(e) => setDraft({ ...draft, hold: e.target.value })} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-qr`}>Counter QR stays open (minutes)</Label>
          <Input id={`${ids}-qr`} inputMode="numeric" value={draft.qr} disabled={disabled} onChange={(e) => setDraft({ ...draft, qr: e.target.value })} />
        </div>
      </div>
      <fieldset className="space-y-2">
        <legend className="font-medium">When the gateway is down</legend>
        {(
          [
            ["pay_at_counter", "Book anyway; the patient pays at the counter"],
            ["pause", "Stop online bookings that need payment until it is back"],
          ] as const
        ).map(([value, label]) => (
          <label key={value} className="flex min-h-11 items-center gap-2 text-body-sm">
            <input type="radio" name={`${ids}-fallback`} value={value} checked={draft.fallback === value} disabled={disabled} onChange={() => setDraft({ ...draft, fallback: value })} />
            {label}
          </label>
        ))}
      </fieldset>
      <fieldset className="space-y-2">
        <legend className="font-medium">Refund when the patient cancels</legend>
        <p className="text-body-sm text-muted-foreground">Cancelled at least this many hours before the visit, this share is refunded to the original payment.</p>
        {draft.tiers.length === 0 ? <p className="text-body-sm">No refund rules: every refund needs a finance approval.</p> : null}
        <ul className="space-y-2">
          {draft.tiers.map((tier, index) => (
            <li key={index} className="flex flex-wrap items-end gap-2">
              <div className="space-y-1">
                <Label htmlFor={`${ids}-h${index}`}>Hours before</Label>
                <Input id={`${ids}-h${index}`} className="w-28" inputMode="numeric" value={tier.hours} disabled={disabled}
                  onChange={(e) => setDraft({ ...draft, tiers: draft.tiers.map((t, i) => (i === index ? { ...t, hours: e.target.value } : t)) })} />
              </div>
              <div className="space-y-1">
                <Label htmlFor={`${ids}-p${index}`}>Refund %</Label>
                <Input id={`${ids}-p${index}`} className="w-24" inputMode="numeric" value={tier.percent} disabled={disabled}
                  onChange={(e) => setDraft({ ...draft, tiers: draft.tiers.map((t, i) => (i === index ? { ...t, percent: e.target.value } : t)) })} />
              </div>
              {manage ? (
                <Button type="button" variant="ghost" aria-label={`Remove refund rule ${index + 1}`} disabled={disabled}
                  onClick={() => setDraft({ ...draft, tiers: draft.tiers.filter((_, i) => i !== index) })}>
                  <Trash2 aria-hidden />
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
        {manage && draft.tiers.length < 10 ? (
          <Button type="button" variant="outline" size="sm" disabled={disabled} onClick={() => setDraft({ ...draft, tiers: [...draft.tiers, { hours: "24", percent: "100" }] })}>
            <Plus aria-hidden /> Add refund rule
          </Button>
        ) : null}
      </fieldset>
      <fieldset className="space-y-2">
        <legend className="font-medium">Pay to confirm, by department</legend>
        {rules.departments.length === 0 ? <p className="text-body-sm">No departments yet.</p> : null}
        <ul className="divide-y rounded-lg border">
          {rules.departments.map((d) => {
            const key = keyOf(d.branch_id, d.department_id);
            const entry = draft.departments[key];
            const setEntry = (next: Partial<typeof entry>) => setDraft({ ...draft, departments: { ...draft.departments, [key]: { ...entry, ...next } } });
            return (
              <li key={key} className="flex flex-col gap-2 p-3 md:flex-row md:items-center md:justify-between">
                <div>
                  <p className="font-medium">{d.department_name}</p>
                  <p className="text-body-sm text-muted-foreground">{d.branch_name}{d.is_emergency ? " · Emergency: never waits for payment" : ""}</p>
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <label className="flex min-h-11 items-center gap-2 text-body-sm">
                    <Switch checked={entry.pay} disabled={disabled || d.is_emergency} onCheckedChange={(pay) => setEntry({ pay })}
                      aria-label={`Pay to confirm at ${d.department_name}, ${d.branch_name}`} />
                    {entry.pay ? "Pay to confirm" : "Pay at visit"}
                  </label>
                  {entry.pay ? (
                    <div className="flex items-center gap-2">
                      <Label htmlFor={`${ids}-${key}`} className="text-body-sm">Own hold (minutes)</Label>
                      <Input id={`${ids}-${key}`} className="w-24" inputMode="numeric" placeholder={draft.hold} value={entry.hold} disabled={disabled} onChange={(e) => setEntry({ hold: e.target.value })} />
                    </div>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
      </fieldset>
      {problem ? (
        <p id={`${ids}-problem`} role="alert" className="text-body-sm text-destructive">
          {problem}
        </p>
      ) : null}
      <InlineError title="The payment rules were not saved" error={save.error} />
      {manage ? (
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
          Save payment rules
        </Button>
      ) : null}
    </form>
  );
}
