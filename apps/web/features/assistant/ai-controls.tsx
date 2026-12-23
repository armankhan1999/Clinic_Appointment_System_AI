"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BarChart3, CircleCheck, CircleX, LoaderCircle, Power } from "lucide-react";
import { useId, useMemo, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import { StepUpNotice, needsFreshSignIn } from "@/features/staff/step-up";
import { getAiSwitch, getAiUsage, setAiSwitch, type UsageRow } from "@/lib/api/assistant";
import { useSession } from "@/lib/session";
import { can } from "@/lib/permissions";
import { Button } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { Textarea } from "@slotsense/ui/textarea";

import { assistantKeys } from "./keys";

const MAX_REASON = 500;
const USAGE_DAYS = 30;
const PURPOSE: Record<string, string> = { chat: "Patient chats", reply_draft: "Suggested replies", draft: "Suggested replies" };
const CHANNEL: Record<string, string> = { whatsapp: "WhatsApp", telegram: "Telegram", webchat: "Web chat", staff: "Staff console" };

const isoDay = (date: Date) => date.toISOString().slice(0, 10);
const number = new Intl.NumberFormat("en-IN");

export function AiControlsPage() {
  const session = useSession();
  return (
    <>
      <PageHeader
        title="AI switch and usage"
        description="Switch the assistant's AI off for your hospital in one step, and see how much it is used."
      />
      <div className="space-y-6">
        {can(session.data, "assistant.settings.manage") ? <AiSwitchPanel /> : null}
        {can(session.data, "assistant.usage.read") ? <UsagePanel /> : null}
      </div>
    </>
  );
}

function AiSwitchPanel() {
  const ids = useId();
  const queryClient = useQueryClient();
  const notify = useToast();
  const state = useQuery({ queryKey: assistantKeys.aiSwitch, queryFn: ({ signal }) => getAiSwitch(signal) });
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);
  const change = useMutation({
    mutationFn: ({ on, why }: { on: boolean; why: string | null }) => setAiSwitch(on, why),
    onSuccess: (data) => {
      queryClient.setQueryData(assistantKeys.aiSwitch, data);
      setReason("");
      notify(
        data.ai_enabled
          ? { tone: "success", title: "AI switched on", description: "Patients get the assistant again from their next message." }
          : { tone: "success", title: "AI switched off", description: "Within a minute, patients get buttons and 'Talk to staff' instead." },
      );
    },
  });
  const stepUp = needsFreshSignIn(change.error);

  function submit(event: FormEvent, on: boolean) {
    event.preventDefault();
    const why = reason.trim();
    if (!on && why === "") {
      setReasonError("Say why AI is being switched off. Your team and SlotSense see this reason.");
      return;
    }
    setReasonError(null);
    change.mutate({ on, why: why === "" ? null : why });
  }

  return (
    <section aria-labelledby={`${ids}-title`} className="space-y-3 rounded-xl border bg-card p-4">
      <h2 id={`${ids}-title`} className="text-title font-semibold">
        AI switch
      </h2>
      <RefetchNotice query={state} what="the AI switch" />
      {state.isPending ? (
        <LoadingState label="Loading the AI switch" rows={1} />
      ) : state.isLoadingError ? (
        <ErrorState what="the AI switch" error={state.error} onRetry={() => void state.refetch()} />
      ) : (
        <form onSubmit={(event) => submit(event, !state.data.ai_enabled)} className="space-y-3">
          <p className="flex items-center gap-1.5" role="status">
            {state.data.ai_enabled ? (
              <>
                <CircleCheck aria-hidden className="size-4 text-status-completed" />
                <span className="font-medium">AI is on</span> for your hospital.
              </>
            ) : (
              <>
                <CircleX aria-hidden className="size-4 text-destructive" />
                <span className="font-medium">AI is off.</span> Patients get buttons for booking and &apos;Talk to staff&apos;;
                emergency replies still work.
              </>
            )}
          </p>
          <div className="space-y-1.5">
            <label htmlFor={`${ids}-reason`} className="font-medium">
              Reason {state.data.ai_enabled ? "(needed to switch off)" : "(optional)"}
            </label>
            <Textarea
              id={`${ids}-reason`}
              value={reason}
              maxLength={MAX_REASON}
              rows={2}
              aria-invalid={reasonError ? true : undefined}
              aria-describedby={reasonError ? `${ids}-reason-error` : `${ids}-reason-hint`}
              onChange={(event) => setReason(event.target.value)}
            />
            <p id={`${ids}-reason-hint`} className="text-sm text-muted-foreground">
              Up to {MAX_REASON} characters. The change is recorded in the activity log. You may be asked to sign in again.
            </p>
            {reasonError ? (
              <p id={`${ids}-reason-error`} role="alert" className="text-sm text-destructive">
                {reasonError}
              </p>
            ) : null}
          </div>
          {stepUp ? <StepUpNotice /> : <InlineError title="The AI switch was not changed" error={change.error} />}
          <Button type="submit" variant={state.data.ai_enabled ? "destructive" : "default"} disabled={change.isPending}>
            {change.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Power aria-hidden />}
            {state.data.ai_enabled ? "Switch AI off" : "Switch AI on"}
          </Button>
        </form>
      )}
    </section>
  );
}

function UsagePanel() {
  const ids = useId();
  const today = useMemo(() => new Date(), []);
  const [to, setTo] = useState(isoDay(today));
  const [from, setFrom] = useState(isoDay(new Date(today.getTime() - (USAGE_DAYS - 1) * 86_400_000)));
  const usage = useQuery({ queryKey: assistantKeys.usage(from, to), queryFn: ({ signal }) => getAiUsage(from, to, signal) });
  const totals = usage.data?.rows.reduce(
    (sum, row) => ({
      calls: sum.calls + row.calls,
      tokens: sum.tokens + row.tokens_in + row.tokens_out,
      conversations: sum.conversations + row.conversations,
    }),
    { calls: 0, tokens: 0, conversations: 0 },
  );

  return (
    <section aria-labelledby={`${ids}-title`} className="space-y-3 rounded-xl border bg-card p-4">
      <h2 id={`${ids}-title`} className="text-title font-semibold">
        AI usage
      </h2>
      <div className="flex flex-wrap items-end gap-4">
        <div className="space-y-1.5">
          <label htmlFor={`${ids}-from`} className="font-medium">
            From
          </label>
          <Input id={`${ids}-from`} type="date" value={from} max={to} onChange={(e) => e.target.value && setFrom(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <label htmlFor={`${ids}-to`} className="font-medium">
            To
          </label>
          <Input id={`${ids}-to`} type="date" value={to} min={from} onChange={(e) => e.target.value && setTo(e.target.value)} />
        </div>
      </div>
      <RefetchNotice query={usage} what="the AI usage" />
      {usage.isPending ? (
        <LoadingState label="Loading the AI usage" rows={3} />
      ) : usage.isLoadingError ? (
        <ErrorState what="the AI usage" error={usage.error} onRetry={() => void usage.refetch()} />
      ) : usage.data.rows.length === 0 ? (
        <EmptyState icon={BarChart3} title="No AI use in these days" description="Model calls appear here the day they are made." />
      ) : (
        <>
          <dl className="grid grid-cols-3 gap-3 text-sm">
            <div>
              <dt className="text-muted-foreground">Model calls</dt>
              <dd className="text-lg font-semibold">{number.format(totals?.calls ?? 0)}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Conversations</dt>
              <dd className="text-lg font-semibold">{number.format(totals?.conversations ?? 0)}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Tokens</dt>
              <dd className="text-lg font-semibold">{number.format(totals?.tokens ?? 0)}</dd>
            </div>
          </dl>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <caption className="sr-only">AI usage per day, channel and purpose</caption>
              <thead>
                <tr className="border-b text-left">
                  <th scope="col" className="py-2 pr-3 font-medium">Day</th>
                  <th scope="col" className="py-2 pr-3 font-medium">Channel</th>
                  <th scope="col" className="py-2 pr-3 font-medium">Purpose</th>
                  <th scope="col" className="py-2 pr-3 text-right font-medium">Calls</th>
                  <th scope="col" className="py-2 pr-3 text-right font-medium">Conversations</th>
                  <th scope="col" className="py-2 text-right font-medium">Tokens</th>
                </tr>
              </thead>
              <tbody>
                {usage.data.rows.map((row: UsageRow) => (
                  <tr key={`${row.day}-${row.channel}-${row.purpose}`} className="border-b last:border-0">
                    <td className="py-2 pr-3">{row.day}</td>
                    <td className="py-2 pr-3">{CHANNEL[row.channel] ?? row.channel}</td>
                    <td className="py-2 pr-3">{PURPOSE[row.purpose] ?? row.purpose}</td>
                    <td className="py-2 pr-3 text-right">{number.format(row.calls)}</td>
                    <td className="py-2 pr-3 text-right">{number.format(row.conversations)}</td>
                    <td className="py-2 text-right">{number.format(row.tokens_in + row.tokens_out)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!usage.data.priced ? (
            <p className="text-sm text-muted-foreground">Costs appear here once your plan&apos;s AI rates are set.</p>
          ) : null}
        </>
      )}
    </section>
  );
}
