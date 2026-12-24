"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Pencil, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import { newIdempotencyKey } from "@/lib/api/family";
import {
  PAYER_KINDS,
  createPayer,
  fieldMessages,
  getPayers,
  getValidity,
  insuranceKeys,
  saveValidity,
  updatePayer,
  type Payer,
  type PayerItem,
  type PayerKind,
  type ValiditySetting,
} from "@/lib/api/insurance";
import { can } from "@/lib/permissions";
import { useSession } from "@/lib/session";
import { Button } from "@slotsense/ui/button";
import { Input } from "@slotsense/ui/input";
import { Label } from "@slotsense/ui/label";

export const KIND_LABELS: Record<PayerKind, string> = {
  insurer: "Insurer",
  tpa: "TPA",
  government_scheme: "Government scheme",
  corporate: "Corporate",
};
export const SELECT_CLASS = "h-11 w-full rounded-md border bg-background px-3 text-body-sm";

export function InsuranceSettingsPage() {
  const session = useSession();
  const manage = can(session.data, "payers.manage");
  return (
    <>
      <PageHeader
        title="Insurance settings"
        description="Payers with the items they do not pay and the documents they need, the TPA desk contact, and how long an estimate stays valid."
      />
      <div className="space-y-6">
        <ValiditySection manage={manage} />
        <PayersSection manage={manage} />
      </div>
    </>
  );
}

function ValiditySection({ manage }: { manage: boolean }) {
  const validity = useQuery({ queryKey: insuranceKeys.validity, queryFn: ({ signal }) => getValidity(signal) });
  return (
    <section aria-labelledby="validity-heading" className="space-y-3 rounded-xl border bg-card p-4">
      <h2 id="validity-heading" className="text-title font-semibold">
        Estimate validity
      </h2>
      <RefetchNotice query={validity} what="the estimate validity" />
      {validity.isPending ? (
        <LoadingState label="Loading the estimate validity" rows={1} />
      ) : validity.isLoadingError ? (
        <ErrorState what="the estimate validity" error={validity.error} onRetry={() => void validity.refetch()} />
      ) : (
        <ValidityForm key={validity.data.version} setting={validity.data} manage={manage} />
      )}
    </section>
  );
}

function ValidityForm({ setting, manage }: { setting: ValiditySetting; manage: boolean }) {
  const ids = useId();
  const notify = useToast();
  const queryClient = useQueryClient();
  const [days, setDays] = useState(String(setting.validity_days));
  const [problem, setProblem] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (value: number) => saveValidity(value, setting.version),
    onSuccess: (saved) => {
      queryClient.setQueryData(insuranceKeys.validity, saved);
      notify({ tone: "success", title: "Estimate validity saved", description: "Estimates issued from now on use it." });
    },
  });
  const serverProblem = fieldMessages(save.error).validity_days;

  function submit(event: FormEvent) {
    event.preventDefault();
    const value = /^\d+$/.test(days.trim()) ? Number(days) : Number.NaN;
    if (!(value >= 1 && value <= 90)) {
      setProblem("An estimate is valid for 1 to 90 days.");
      return;
    }
    setProblem(null);
    save.mutate(value);
  }

  const shown = problem ?? serverProblem ?? null;
  return (
    <form onSubmit={submit} noValidate className="flex flex-wrap items-end gap-3">
      <div className="space-y-1.5">
        <Label htmlFor={`${ids}-days`}>Days an estimate stays valid</Label>
        <Input
          id={`${ids}-days`}
          className="w-32"
          inputMode="numeric"
          value={days}
          disabled={!manage || save.isPending}
          aria-invalid={shown ? true : undefined}
          aria-describedby={shown ? `${ids}-days-error` : `${ids}-days-hint`}
          onChange={(event) => setDays(event.target.value)}
        />
        {shown ? (
          <p id={`${ids}-days-error`} role="alert" className="text-body-sm text-destructive">
            {shown}
          </p>
        ) : (
          <p id={`${ids}-days-hint`} className="text-body-sm text-muted-foreground">
            1 to 90 days. Estimates already issued keep their date.
          </p>
        )}
      </div>
      {manage ? (
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
          Save validity
        </Button>
      ) : null}
      {serverProblem ? null : <InlineError title="The estimate validity was not saved" error={save.error} />}
    </form>
  );
}

function PayersSection({ manage }: { manage: boolean }) {
  const payers = useQuery({ queryKey: insuranceKeys.payers, queryFn: ({ signal }) => getPayers(signal) });
  const [editing, setEditing] = useState<Payer | "new" | null>(null);
  return (
    <section aria-labelledby="payers-heading" className="space-y-3 rounded-xl border bg-card p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="payers-heading" className="text-title font-semibold">
          Payers
        </h2>
        {manage && editing === null ? (
          <Button type="button" variant="outline" size="sm" onClick={() => setEditing("new")}>
            <Plus aria-hidden /> Add payer
          </Button>
        ) : null}
      </div>
      <p className="text-body-sm text-muted-foreground">
        A change applies to estimates and cases created after you save it; earlier ones keep the lists they started with.
      </p>
      <RefetchNotice query={payers} what="your payers" />
      {editing !== null ? (
        <PayerEditor
          key={editing === "new" ? "new" : `${editing.id}:${editing.version}`}
          payer={editing === "new" ? null : editing}
          onDone={() => setEditing(null)}
        />
      ) : null}
      {payers.isPending ? (
        <LoadingState label="Loading your payers" rows={3} />
      ) : payers.isLoadingError ? (
        <ErrorState what="your payers" error={payers.error} onRetry={() => void payers.refetch()} />
      ) : payers.data.length === 0 ? (
        <EmptyState icon={ShieldCheck} title="No payers yet" description="Add the insurers, TPAs and schemes your hospital works with." />
      ) : (
        <ul className="divide-y rounded-lg border">
          {payers.data.map((payer) => (
            <li key={payer.id} className="flex flex-col gap-2 p-3 md:flex-row md:items-center md:justify-between">
              <div>
                <p className="font-medium">
                  {payer.name} <span className="text-body-sm text-muted-foreground">({KIND_LABELS[payer.kind]})</span>
                </p>
                <p className="text-body-sm text-muted-foreground">
                  {payer.status === "active" ? "Active" : "Inactive"} · {payer.non_payables.length} non-payable items ·{" "}
                  {payer.checklist.length} documents
                  {payer.desk_contact ? ` · TPA desk: ${payer.desk_contact}` : ""}
                </p>
              </div>
              {manage ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  aria-label={`Edit ${payer.name}`}
                  disabled={editing !== null}
                  onClick={() => setEditing(payer)}
                >
                  <Pencil aria-hidden /> Edit
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

type ItemDraft = { code: string | null; name: string; required: boolean };

function codeOf(name: string, taken: Set<string>): string {
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 34) || "item";
  let code = base;
  for (let n = 2; taken.has(code); n += 1) code = `${base}_${n}`;
  taken.add(code);
  return code;
}

function toItems(drafts: ItemDraft[]): PayerItem[] {
  const taken = new Set(drafts.flatMap((d) => (d.code ? [d.code] : [])));
  return drafts
    .filter((d) => d.name.trim() !== "")
    .map((d) => ({ code: d.code ?? codeOf(d.name, taken), name: d.name.trim(), required: d.required }));
}

function PayerEditor({ payer, onDone }: { payer: Payer | null; onDone: () => void }) {
  const ids = useId();
  const notify = useToast();
  const queryClient = useQueryClient();
  const [key] = useState(newIdempotencyKey);
  const [code, setCode] = useState(payer?.code ?? "");
  const [name, setName] = useState(payer?.name ?? "");
  const [kind, setKind] = useState<PayerKind>(payer?.kind ?? "insurer");
  const [contact, setContact] = useState(payer?.desk_contact ?? "");
  const [active, setActive] = useState(payer?.status !== "inactive");
  const [nonPayables, setNonPayables] = useState<ItemDraft[]>(payer?.non_payables.map((i) => ({ ...i })) ?? []);
  const [checklist, setChecklist] = useState<ItemDraft[]>(payer?.checklist.map((i) => ({ ...i })) ?? []);
  const [problem, setProblem] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => {
      const lists = { non_payables: toItems(nonPayables), checklist: toItems(checklist) };
      const status = active ? ("active" as const) : ("inactive" as const);
      if (payer === null) {
        const contactPart = contact.trim() ? { desk_contact: contact.trim() } : {};
        return createPayer({ code: code.trim(), name: name.trim(), kind, status, ...contactPart, ...lists }, key);
      }
      return updatePayer(payer.id, { name: name.trim(), kind, status, desk_contact: contact.trim(), ...lists }, payer.version);
    },
    onSuccess: async (saved) => {
      await queryClient.invalidateQueries({ queryKey: insuranceKeys.payers });
      notify({ tone: "success", title: `${saved.name} saved`, description: "New estimates and cases use these lists." });
      onDone();
    },
  });
  const fields = fieldMessages(save.error);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (payer === null && !/^[a-z0-9_]{1,40}$/.test(code.trim())) {
      setProblem("The code is 1 to 40 lowercase letters, digits or underscores, such as star_health.");
      return;
    }
    if (name.trim() === "") {
      setProblem("Enter the payer's name.");
      return;
    }
    setProblem(null);
    save.mutate();
  }

  const busy = save.isPending;
  return (
    <form onSubmit={submit} noValidate className="space-y-5 rounded-lg border border-primary/30 p-4" aria-labelledby={`${ids}-title`}>
      <h3 id={`${ids}-title`} className="font-semibold">
        {payer === null ? "Add a payer" : `Edit ${payer.name}`}
      </h3>
      <div className="grid gap-4 md:grid-cols-2">
        {payer === null ? (
          <div className="space-y-1.5">
            <Label htmlFor={`${ids}-code`}>Code</Label>
            <Input id={`${ids}-code`} value={code} disabled={busy} onChange={(e) => setCode(e.target.value)} aria-describedby={`${ids}-code-hint`} />
            <p id={`${ids}-code-hint`} className="text-body-sm text-muted-foreground">
              Lowercase, for example star_health. It cannot change later.
            </p>
            {fields.code ? <p className="text-body-sm text-destructive">{fields.code}</p> : null}
          </div>
        ) : null}
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-name`}>Name</Label>
          <Input id={`${ids}-name`} maxLength={120} value={name} disabled={busy} onChange={(e) => setName(e.target.value)} />
          {fields.name ? <p className="text-body-sm text-destructive">{fields.name}</p> : null}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-kind`}>Kind</Label>
          <select id={`${ids}-kind`} className={SELECT_CLASS} value={kind} disabled={busy} onChange={(e) => setKind(e.target.value as PayerKind)}>
            {PAYER_KINDS.map((value) => (
              <option key={value} value={value}>
                {KIND_LABELS[value]}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-contact`}>TPA desk contact (work phone or email)</Label>
          <Input id={`${ids}-contact`} maxLength={254} value={contact} disabled={busy} onChange={(e) => setContact(e.target.value)} />
          {fields.desk_contact ? <p className="text-body-sm text-destructive">{fields.desk_contact}</p> : null}
        </div>
        <label className="flex min-h-11 items-center gap-2 text-body-sm">
          <input type="checkbox" checked={active} disabled={busy} onChange={(e) => setActive(e.target.checked)} />
          Active: offered on new estimates and cases
        </label>
      </div>
      <ItemList
        legend="Items this payer does not pay"
        addLabel="Add non-payable item"
        items={nonPayables}
        setItems={setNonPayables}
        limit={200}
        busy={busy}
        errors={fields}
        pointer="non_payables"
      />
      <ItemList
        legend="Documents to collect before admission"
        addLabel="Add document"
        items={checklist}
        setItems={setChecklist}
        limit={50}
        busy={busy}
        errors={fields}
        pointer="checklist"
        withRequired
      />
      {problem ? (
        <p role="alert" className="text-body-sm text-destructive">
          {problem}
        </p>
      ) : null}
      <InlineError title="The payer was not saved" error={save.error} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? <LoaderCircle aria-hidden className="animate-spin" /> : null}
          Save payer
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function ItemList({
  legend,
  addLabel,
  items,
  setItems,
  limit,
  busy,
  errors,
  pointer,
  withRequired = false,
}: {
  legend: string;
  addLabel: string;
  items: ItemDraft[];
  setItems: (next: ItemDraft[]) => void;
  limit: number;
  busy: boolean;
  errors: Record<string, string>;
  pointer: string;
  withRequired?: boolean;
}) {
  const ids = useId();
  return (
    <fieldset className="space-y-2">
      <legend className="font-medium">{legend}</legend>
      {items.length === 0 ? <p className="text-body-sm text-muted-foreground">None yet.</p> : null}
      <ul className="space-y-2">
        {items.map((item, index) => {
          const error = errors[`${pointer}.${index}.name`] ?? errors[`${pointer}.${index}.code`];
          return (
            <li key={index} className="flex flex-wrap items-center gap-2">
              <Label htmlFor={`${ids}-${index}`} className="sr-only">
                {`${legend}, item ${index + 1}`}
              </Label>
              <Input
                id={`${ids}-${index}`}
                className="min-w-0 flex-1"
                maxLength={120}
                value={item.name}
                disabled={busy}
                aria-invalid={error ? true : undefined}
                onChange={(e) => setItems(items.map((it, i) => (i === index ? { ...it, name: e.target.value } : it)))}
              />
              {withRequired ? (
                <label className="flex min-h-11 items-center gap-2 text-body-sm">
                  <input
                    type="checkbox"
                    checked={item.required}
                    disabled={busy}
                    onChange={(e) => setItems(items.map((it, i) => (i === index ? { ...it, required: e.target.checked } : it)))}
                  />
                  Required
                </label>
              ) : null}
              <Button
                type="button"
                variant="ghost"
                aria-label={`Remove ${item.name || `item ${index + 1}`}`}
                disabled={busy}
                onClick={() => setItems(items.filter((_, i) => i !== index))}
              >
                <Trash2 aria-hidden />
              </Button>
              {error ? <p className="w-full text-body-sm text-destructive">{error}</p> : null}
            </li>
          );
        })}
      </ul>
      {items.length < limit ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => setItems([...items, { code: null, name: "", required: true }])}
        >
          <Plus aria-hidden /> {addLabel}
        </Button>
      ) : null}
    </fieldset>
  );
}
