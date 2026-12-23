"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, LoaderCircle, Save, Send } from "lucide-react";
import { useId, useState, type FormEvent } from "react";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState, RefetchNotice } from "@/components/states";
import { useToast } from "@/components/toaster";
import { StepUpNotice, needsFreshSignIn } from "@/features/staff/step-up";
import {
  contactRoles,
  draftNotice,
  getContacts,
  getNotices,
  getRetention,
  noticeKinds,
  privacyKeys,
  publishNotice,
  retentionFloor,
  updateContacts,
  updateRetention,
  type ContactInput,
  type ContactRole,
  type NoticeKind,
  type NoticeLocale,
  type PrivacyContact,
  type RetentionPolicy,
} from "@/lib/api/privacy";
import { useSession } from "@/lib/session";
import { can } from "@/lib/permissions";
import { Button } from "@slotsense/ui/button";
import { Checkbox } from "@slotsense/ui/checkbox";
import { Input } from "@slotsense/ui/input";
import { Label } from "@slotsense/ui/label";
import { Textarea } from "@slotsense/ui/textarea";

const ROLE_LABEL: Record<ContactRole, string> = {
  dpo: "Data protection officer",
  grievance_officer: "Grievance officer",
  breach_contact: "Breach contact",
};
const CATEGORY_LABEL: Record<string, string> = {
  audit_log: "Audit log",
  security_log: "Security logs",
  chat_messages: "Chat messages",
  call_recordings: "Call recordings",
  transcripts: "Call transcripts",
  prescriptions: "Prescriptions",
  reports: "Reports",
};
const KIND_LABEL: Record<NoticeKind, string> = {
  privacy_notice: "Privacy notice",
  consent_text: "Consent wording",
  recording_notice: "Call recording notice",
  teleconsult_consent: "Teleconsultation consent",
  guardian_consent: "Guardian consent",
};
const LOCALE_LABEL: Record<NoticeLocale, string> = { en: "English", hi: "Hindi" };
const SELECT = "h-11 w-full rounded-md border bg-background px-3 text-body-sm";

export function PrivacySettingsPage() {
  const session = useSession();
  return (
    <>
      <PageHeader
        title="Privacy settings"
        description="Your privacy contacts, how long each kind of record is kept, and the wording patients agree to."
      />
      <div className="space-y-6">
        <ContactsPanel editable={can(session.data, "privacy_contacts.manage")} />
        {can(session.data, "retention.manage") ? <RetentionPanel /> : null}
        {can(session.data, "consent_notices.manage") ? <NoticesPanel /> : null}
      </div>
    </>
  );
}

const emptyContact: ContactInput = { name: "", email: "", phone: null, is_public: true };

function ContactsPanel({ editable }: { editable: boolean }) {
  const ids = useId();
  const queryClient = useQueryClient();
  const notify = useToast();
  const contacts = useQuery({ queryKey: privacyKeys.contacts, queryFn: ({ signal }) => getContacts(signal) });
  const [edits, setEdits] = useState<Partial<Record<ContactRole, ContactInput>>>({});
  const save = useMutation({
    mutationFn: () => updateContacts(edits, contacts.data?.etag ?? ""),
    onSuccess: (data) => {
      queryClient.setQueryData(privacyKeys.contacts, data);
      setEdits({});
      notify({ tone: "success", title: "Privacy contacts saved", description: "Your DPO and chain admins get an email about the change." });
    },
  });
  const current = (role: ContactRole): PrivacyContact | undefined => contacts.data?.data.contacts.find((c) => c.role === role);
  const value = (role: ContactRole): ContactInput => {
    const saved = current(role);
    return edits[role] ?? (saved ? { name: saved.name, email: saved.email, phone: saved.phone, is_public: saved.is_public } : emptyContact);
  };
  const change = (role: ContactRole, patch: Partial<ContactInput>) => setEdits((all) => ({ ...all, [role]: { ...value(role), ...patch } }));

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <section aria-labelledby={`${ids}-title`} className="space-y-3 rounded-xl border bg-card p-4">
      <h2 id={`${ids}-title`} className="text-title font-semibold">
        Privacy contacts
      </h2>
      <RefetchNotice query={contacts} what="the privacy contacts" />
      {contacts.isPending ? (
        <LoadingState label="Loading the privacy contacts" rows={3} />
      ) : contacts.isLoadingError ? (
        <ErrorState what="the privacy contacts" error={contacts.error} onRetry={() => void contacts.refetch()} />
      ) : !editable ? (
        contacts.data.data.contacts.length === 0 ? (
          <EmptyState title="No privacy contacts yet" description="Your data protection officer adds them here." />
        ) : (
          <dl className="grid gap-3 sm:grid-cols-3">
            {contacts.data.data.contacts.map((contact) => (
              <div key={contact.role}>
                <dt className="font-medium">{ROLE_LABEL[contact.role]}</dt>
                <dd>{contact.name}</dd>
                <dd className="text-muted-foreground">{contact.email}</dd>
              </div>
            ))}
          </dl>
        )
      ) : (
        <form onSubmit={submit} className="space-y-4">
          <p className="text-sm text-muted-foreground">
            A hospital goes live only with a data protection officer and a breach contact. A contact can be replaced but not removed.
          </p>
          {contactRoles.map((role) => (
            <fieldset key={role} className="grid gap-3 sm:grid-cols-3">
              <legend className="mb-1 font-medium">{ROLE_LABEL[role]}</legend>
              <div className="space-y-1.5">
                <Label htmlFor={`${ids}-${role}-name`}>Name</Label>
                <Input id={`${ids}-${role}-name`} value={value(role).name} maxLength={120} onChange={(e) => change(role, { name: e.target.value })} />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor={`${ids}-${role}-email`}>Email</Label>
                <Input
                  id={`${ids}-${role}-email`}
                  type="email"
                  value={value(role).email}
                  maxLength={254}
                  onChange={(e) => change(role, { email: e.target.value })}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor={`${ids}-${role}-phone`}>Phone (optional, +91…)</Label>
                <Input
                  id={`${ids}-${role}-phone`}
                  type="tel"
                  value={value(role).phone ?? ""}
                  onChange={(e) => change(role, { phone: e.target.value.trim() === "" ? null : e.target.value.trim() })}
                />
              </div>
              <div className="flex items-center gap-2 sm:col-span-3">
                <Checkbox
                  id={`${ids}-${role}-public`}
                  checked={value(role).is_public}
                  onCheckedChange={(checked) => change(role, { is_public: checked === true })}
                />
                <Label htmlFor={`${ids}-${role}-public`}>Show to patients</Label>
              </div>
            </fieldset>
          ))}
          {needsFreshSignIn(save.error) ? <StepUpNotice /> : <InlineError title="The contacts were not saved" error={save.error} />}
          <Button type="submit" disabled={save.isPending || Object.keys(edits).length === 0}>
            {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
            Save contacts
          </Button>
        </form>
      )}
    </section>
  );
}

function RetentionPanel() {
  const ids = useId();
  const queryClient = useQueryClient();
  const notify = useToast();
  const retention = useQuery({ queryKey: privacyKeys.retention, queryFn: ({ signal }) => getRetention(signal) });
  const [periods, setPeriods] = useState<Record<string, string>>({});
  const save = useMutation({
    mutationFn: () => {
      const policies = (retention.data?.data.policies ?? [])
        .filter((policy) => periods[policy.data_category] !== undefined)
        .map((policy) => ({ data_category: policy.data_category, period_days: Number(periods[policy.data_category]), action: policy.action }));
      return updateRetention(policies, retention.data?.etag ?? "");
    },
    onSuccess: (data) => {
      queryClient.setQueryData(privacyKeys.retention, data);
      setPeriods({});
      notify({ tone: "success", title: "Retention saved", description: "Changed rules run only after a dry run and your approval." });
    },
  });
  const floor = retentionFloor(save.error);
  const stepUp = needsFreshSignIn(save.error);

  const shown = (policy: RetentionPolicy) => periods[policy.data_category] ?? (policy.period_days === null ? "" : String(policy.period_days));

  return (
    <section aria-labelledby={`${ids}-title`} className="space-y-3 rounded-xl border bg-card p-4">
      <h2 id={`${ids}-title`} className="text-title font-semibold">
        Retention
      </h2>
      <RefetchNotice query={retention} what="the retention periods" />
      {retention.isPending ? (
        <LoadingState label="Loading the retention periods" rows={4} />
      ) : retention.isLoadingError ? (
        <ErrorState what="the retention periods" error={retention.error} onRetry={() => void retention.refetch()} />
      ) : (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            save.mutate();
          }}
          className="space-y-3"
        >
          <ul className="space-y-3">
            {retention.data.data.policies.map((policy) => {
              const id = `${ids}-${policy.data_category}`;
              const refused = floor?.category === policy.data_category;
              return (
                <li key={policy.data_category} className="grid items-end gap-2 sm:grid-cols-[1fr_12rem]">
                  <div>
                    <Label htmlFor={id}>{CATEGORY_LABEL[policy.data_category] ?? policy.data_category}</Label>
                    <p id={`${id}-hint`} className="text-sm text-muted-foreground">
                      At least {policy.floor_days} days{policy.default_days === null ? "; your hospital sets the period" : `; default ${policy.default_days} days`}.
                    </p>
                    {refused ? (
                      <p id={`${id}-error`} role="alert" className="text-sm text-destructive">
                        Keep this at least {floor.minimumDays} days.
                      </p>
                    ) : null}
                  </div>
                  <Input
                    id={id}
                    type="number"
                    inputMode="numeric"
                    min={policy.floor_days}
                    value={shown(policy)}
                    aria-invalid={refused ? true : undefined}
                    aria-describedby={refused ? `${id}-error` : `${id}-hint`}
                    onChange={(e) => setPeriods((all) => ({ ...all, [policy.data_category]: e.target.value }))}
                  />
                </li>
              );
            })}
          </ul>
          {stepUp ? <StepUpNotice /> : floor ? null : <InlineError title="The retention periods were not saved" error={save.error} />}
          <Button type="submit" disabled={save.isPending || Object.keys(periods).length === 0}>
            {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
            Save retention
          </Button>
        </form>
      )}
    </section>
  );
}

function NoticesPanel() {
  const ids = useId();
  const queryClient = useQueryClient();
  const notify = useToast();
  const notices = useQuery({ queryKey: privacyKeys.notices, queryFn: ({ signal }) => getNotices(signal) });
  const [kind, setKind] = useState<NoticeKind>("privacy_notice");
  const [locale, setLocale] = useState<NoticeLocale>("en");
  const [body, setBody] = useState("");
  const [formKey, setFormKey] = useState(() => crypto.randomUUID());
  const draft = useMutation({
    mutationFn: () => draftNotice({ kind, locale, body_text: body }, formKey),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: privacyKeys.notices });
      setBody("");
      setFormKey(crypto.randomUUID());
      notify({ tone: "success", title: "Draft saved", description: "Publish it when the wording is final." });
    },
  });
  const publish = useMutation({
    mutationFn: (noticeId: string) => publishNotice(noticeId),
    onSuccess: (data) => {
      void queryClient.invalidateQueries({ queryKey: privacyKeys.notices });
      notify({ tone: "success", title: `Version ${data.version_no} published`, description: "New consents use it; earlier ones keep theirs." });
    },
  });
  const versions = notices.data?.notices.filter((n) => n.kind === kind && n.locale === locale) ?? [];

  return (
    <section aria-labelledby={`${ids}-title`} className="space-y-3 rounded-xl border bg-card p-4">
      <h2 id={`${ids}-title`} className="text-title font-semibold">
        Notice and consent wording
      </h2>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-kind`}>Wording</Label>
          <select id={`${ids}-kind`} className={SELECT} value={kind} onChange={(e) => setKind(e.target.value as NoticeKind)}>
            {noticeKinds.map((each) => (
              <option key={each} value={each}>
                {KIND_LABEL[each]}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${ids}-locale`}>Language</Label>
          <select id={`${ids}-locale`} className={SELECT} value={locale} onChange={(e) => setLocale(e.target.value as NoticeLocale)}>
            <option value="en">{LOCALE_LABEL.en}</option>
            <option value="hi">{LOCALE_LABEL.hi}</option>
          </select>
        </div>
      </div>
      <RefetchNotice query={notices} what="the notice versions" />
      {notices.isPending ? (
        <LoadingState label="Loading the notice versions" rows={2} />
      ) : notices.isLoadingError ? (
        <ErrorState what="the notice versions" error={notices.error} onRetry={() => void notices.refetch()} />
      ) : versions.length === 0 ? (
        <EmptyState icon={FileText} title="No versions yet" description="Write the first draft below." />
      ) : (
        <ol className="space-y-2" aria-label="Versions, newest first">
          {versions.map((version) => (
            <li key={version.id} className="rounded-lg border p-3">
              <p className="font-medium">
                Version {version.version_no} · {version.status}
                {version.published_at ? ` · published ${new Date(version.published_at).toLocaleDateString("en-IN")}` : ""}
              </p>
              <p className="mt-1 whitespace-pre-wrap text-sm" lang={version.locale}>
                {version.body_text}
              </p>
              {version.status === "draft" ? (
                <Button type="button" className="mt-2" size="sm" disabled={publish.isPending} onClick={() => publish.mutate(version.id)}>
                  <Send aria-hidden />
                  Publish version {version.version_no}
                </Button>
              ) : null}
            </li>
          ))}
        </ol>
      )}
      {needsFreshSignIn(publish.error) ? <StepUpNotice /> : <InlineError title="The version was not published" error={publish.error} />}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          draft.mutate();
        }}
        className="space-y-2"
      >
        <Label htmlFor={`${ids}-body`}>
          New {KIND_LABEL[kind].toLowerCase()} in {LOCALE_LABEL[locale]}
        </Label>
        <Textarea id={`${ids}-body`} lang={locale} rows={5} maxLength={20_000} value={body} onChange={(e) => setBody(e.target.value)} />
        <InlineError title="The draft was not saved" error={draft.error} />
        <Button type="submit" variant="outline" disabled={draft.isPending || body.trim() === ""}>
          {draft.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
          Save draft
        </Button>
      </form>
    </section>
  );
}
