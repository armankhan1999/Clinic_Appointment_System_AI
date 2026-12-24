"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, LoaderCircle, MessageSquareText, Search, ShieldAlert, UserCheck, UserPlus, Users } from "lucide-react";
import Link from "next/link";
import { useId, useMemo, useState } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";
import { z } from "zod";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, InlineError, LoadingState } from "@/components/states";
import { useToast } from "@/components/toaster";
import { RELATIONSHIP_NAMES } from "@/features/admin/settings/family-settings";
import {
  SEXES,
  addMember,
  existingMemberId,
  familyLimit,
  getFamily,
  newIdempotencyKey,
  searchByMobile,
  sendConsentCode,
  type ConsentCode,
  type DeskConsent,
  type Family,
  type Member,
  type SearchResult,
} from "@/lib/api/family";
import { getBranches } from "@/lib/api/org";
import { formatLongDate } from "@/lib/dates";
import { can } from "@/lib/permissions";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { isApiError } from "@slotsense/api-client/errors";
import { Button, buttonVariants } from "@slotsense/ui/button";
import { Checkbox } from "@slotsense/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@slotsense/ui/dialog";
import { Field, FieldDescription, FieldError, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@slotsense/ui/select";

const SEX_NAMES: Record<(typeof SEXES)[number], string> = {
  female: "Female",
  male: "Male",
  other: "Other",
  undisclosed: "Prefers not to say",
};

/** An Indian mobile number, with or without +91, or another country's number in E.164; the API checks it again. */
export function isMobile(raw: string): boolean {
  const digits = raw.replace(/[\s-]/g, "");
  const national = digits.startsWith("+91") ? digits.slice(3) : digits.length === 12 && digits.startsWith("91") ? digits.slice(2) : digits;
  return /^[6-9]\d{9}$/.test(national) || /^\+[1-9]\d{7,14}$/.test(digits);
}

export const mobileSearchSchema = z.object({
  mobile: z
    .string()
    .trim()
    .refine(isMobile, "Enter a 10-digit mobile number."),
  branch: z.string(),
});
type MobileSearchForm = z.infer<typeof mobileSearchSchema>;

/** Same limits as the API (E06-S02-AC2), never looser: 2 to 100 characters, no digits, born up to 120 years ago. */
export function memberFormSchema(today: string) {
  const oldest = `${Number(today.slice(0, 4)) - 120}${today.slice(4)}`;
  return z
    .object({
      full_name: z
        .string()
        .trim()
        .min(2, "Enter the full name, 2 to 100 letters.")
        .max(100, "Enter the full name, 2 to 100 letters.")
        .refine((name) => !/\d/.test(name), "A name cannot contain digits."),
      date_of_birth: z
        .string()
        .regex(/^\d{4}-\d{2}-\d{2}$/, "Enter the date of birth.")
        .refine((day) => day <= today, "The date of birth cannot be in the future.")
        .refine((day) => day >= oldest, "The date of birth cannot be more than 120 years ago."),
      sex: z.enum(SEXES, { error: "Choose one." }),
      relationship: z.string().min(1, "Choose one."),
      consent_method: z.enum(["verbal", "otp"]),
      verbal_consent_recorded: z.boolean(),
      code: z.string(),
    })
    .superRefine((value, ctx) => {
      if (value.consent_method === "verbal" && !value.verbal_consent_recorded) {
        ctx.addIssue({ code: "custom", path: ["verbal_consent_recorded"], message: "Tick this once the holder has agreed aloud." });
      }
      if (value.consent_method === "otp" && !/^\d{6}$/.test(value.code)) {
        ctx.addIssue({ code: "custom", path: ["code"], message: "Enter the 6-digit code from the holder's phone." });
      }
    });
}
type MemberForm = z.infer<ReturnType<typeof memberFormSchema>>;

export function isMinorOn(dateOfBirth: string, today: string): boolean {
  const years = Number(today.slice(0, 4)) - Number(dateOfBirth.slice(0, 4));
  const birthdayPassed = today.slice(5) >= dateOfBirth.slice(5);
  return (birthdayPassed ? years : years - 1) < 18;
}

/** What the desk sees about a refused add: the existing member, the hospital's limit, or the API's message. */
export function addMemberProblem(error: unknown, members: readonly Member[]): string | null {
  const existing = existingMemberId(error);
  if (existing) {
    const member = members.find((m) => m.person_id === existing);
    return member ? `${member.full_name} is already in this family.` : "This person is already in this family.";
  }
  const limit = familyLimit(error);
  if (limit !== null) return `This hospital allows ${limit} family members on one mobile number. Remove a member first.`;
  return null;
}

export function memberLine(member: Pick<Member, "full_name" | "relationship" | "date_of_birth">): string {
  const born = member.date_of_birth ? formatLongDate(member.date_of_birth) : "date of birth not recorded";
  return `${member.full_name} (${RELATIONSHIP_NAMES[member.relationship].toLowerCase()}, ${born})`;
}

const ANY_BRANCH = "any";

export function FamilyPanel() {
  const session = useSession();
  const form = useForm<MobileSearchForm>({
    resolver: zodResolver(mobileSearchSchema),
    defaultValues: { mobile: "", branch: ANY_BRANCH },
  });
  const branches = useQuery({ queryKey: queryKeys.orgBranches, queryFn: ({ signal }) => getBranches(signal) });
  const search = useMutation({
    mutationFn: (values: MobileSearchForm) =>
      searchByMobile(values.mobile, values.branch === ANY_BRANCH ? undefined : values.branch),
  });
  const error = form.formState.errors.mobile;
  const chain = (branches.data?.items.length ?? 0) > 1;

  return (
    <>
      <PageHeader
        title="Patients and families"
        description="Find a family by the mobile number they book with."
        actions={
          can(session.data, "patients.identity.decide") ? (
            <div className="flex flex-wrap gap-2">
              <Link href="/patients/change-requests" className={buttonVariants({ variant: "outline" })}>
                <CalendarClock aria-hidden />
                Date-of-birth changes to check
              </Link>
              <Link href="/patients/profile-claims" className={buttonVariants({ variant: "outline" })}>
                <UserCheck aria-hidden />
                Profile claims to review
              </Link>
            </div>
          ) : null
        }
      />
      <form
        noValidate
        role="search"
        aria-label="Find a family"
        onSubmit={form.handleSubmit((values) => search.mutate(values))}
        className="mb-6 flex flex-wrap items-end gap-3 rounded-xl border bg-card p-5"
      >
        <Field data-invalid={!!error} className="min-w-64 flex-1">
          <FieldLabel htmlFor="family-mobile">Mobile number</FieldLabel>
          <Input
            id="family-mobile"
            type="tel"
            inputMode="tel"
            autoComplete="off"
            aria-invalid={!!error}
            aria-describedby="family-mobile-help"
            {...form.register("mobile")}
          />
          <FieldDescription id="family-mobile-help">10 digits, as the family gave it.</FieldDescription>
          <FieldError errors={[error]} />
        </Field>
        {chain ? (
          <Field className="min-w-56">
            <FieldLabel htmlFor="family-branch">Booking at</FieldLabel>
            <Controller
              control={form.control}
              name="branch"
              render={({ field }) => (
                <Select value={field.value} onValueChange={field.onChange}>
                  <SelectTrigger id="family-branch" aria-describedby="family-branch-help">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ANY_BRANCH}>Any branch</SelectItem>
                    {branches.data?.items.map((branch) => (
                      <SelectItem key={branch.id} value={branch.id}>
                        {branch.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            />
            <FieldDescription id="family-branch-help">Finds the record that branch may use.</FieldDescription>
          </Field>
        ) : null}
        <Button type="submit" disabled={search.isPending}>
          {search.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Search aria-hidden />}
          Find family
        </Button>
      </form>
      <InlineError error={search.error} title="The search did not run" />
      <div aria-live="polite">{search.data ? <SearchResults result={search.data} /> : null}</div>
    </>
  );
}

function SearchResults({ result }: { result: SearchResult }) {
  if (result.records_not_shared) {
    return (
      <section aria-labelledby="not-shared-heading" className="rounded-xl border border-status-attention-edge/50 bg-status-attention-bg/60 p-5">
        <h2 id="not-shared-heading" className="flex items-center gap-2 text-title font-medium">
          <ShieldAlert aria-hidden className="size-5 text-status-attention" />
          Records not shared
        </h2>
        <p className="mt-2 text-body-sm">
          This number has a record at a branch run by another legal entity of this hospital group. Records are not
          shared between them, so this branch registers the patient separately.
        </p>
      </section>
    );
  }
  if (result.families.length === 0 && result.unlinked.length === 0) {
    return (
      <EmptyState
        icon={Users}
        title="No family uses this number"
        description="Check the number with the patient. A family is created when someone first signs in with it."
      />
    );
  }
  return (
    <div className="space-y-4">
      {result.families.map((family) => (
        <FamilyCard key={family.account_holder_id} holderId={family.account_holder_id} last4={family.phone_last4} status={family.status} />
      ))}
      {result.unlinked.length > 0 ? (
        <section aria-labelledby="unlinked-heading" className="rounded-xl border bg-card p-5">
          <h2 id="unlinked-heading" className="text-title font-medium">
            Records with this number and no family yet
          </h2>
          <ul className="mt-3 space-y-1 text-body-sm">
            {result.unlinked.map((person) => (
              <li key={person.person_id}>
                <Link href={`/patients/${person.person_id}`} className="font-medium underline-offset-4 hover:underline">
                  {person.full_name}
                </Link>
                {person.date_of_birth ? `, born ${formatLongDate(person.date_of_birth)}` : ""}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

function FamilyCard({ holderId, last4, status }: { holderId: string; last4: string; status: string }) {
  const family = useQuery({ queryKey: queryKeys.family(holderId), queryFn: ({ signal }) => getFamily(holderId, signal) });
  const [adding, setAdding] = useState(false);
  const headingId = useId();
  const active = status === "active";

  return (
    <section aria-labelledby={headingId} className="rounded-xl border bg-card p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id={headingId} className="text-title font-medium">
            Mobile ending {last4}
          </h2>
          {!active ? <p className="text-body-sm text-status-attention">This number is {status}; nobody can be added to it.</p> : null}
        </div>
        {family.data && active ? (
          <Button type="button" variant="outline" disabled={family.data.room_left === 0} onClick={() => setAdding(true)}>
            <UserPlus aria-hidden />
            Add family member
          </Button>
        ) : null}
      </div>
      {family.isPending ? <LoadingState label="Loading the family" rows={2} /> : null}
      {family.isError ? <ErrorState what="the family" error={family.error} onRetry={() => family.refetch()} /> : null}
      {family.data ? (
        <>
          <table className="mt-4 w-full text-body-sm">
            <caption className="sr-only">Members on the number ending {last4}</caption>
            <thead className="text-left text-muted-foreground">
              <tr>
                <th scope="col" className="py-2 pr-3 font-medium">Name</th>
                <th scope="col" className="py-2 pr-3 font-medium">Relationship</th>
                <th scope="col" className="py-2 font-medium">Date of birth</th>
              </tr>
            </thead>
            <tbody>
              {family.data.members.map((member) => (
                <tr key={member.link_id} className="border-t">
                  <th scope="row" className="py-2 pr-3 text-left font-medium">
                    <Link href={`/patients/${member.person_id}`} className="underline-offset-4 hover:underline">
                      {member.full_name}
                    </Link>
                  </th>
                  <td className="py-2 pr-3">{RELATIONSHIP_NAMES[member.relationship]}</td>
                  <td className="py-2">{member.date_of_birth ? formatLongDate(member.date_of_birth) : "Not recorded"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {family.data.room_left === 0 ? (
            <p className="mt-3 text-body-sm text-muted-foreground">
              This number holds the hospital&apos;s limit of {family.data.max_members} members.
            </p>
          ) : null}
          {adding ? <AddMemberDialog holderId={holderId} last4={last4} family={family.data} onClose={() => setAdding(false)} /> : null}
        </>
      ) : null}
    </section>
  );
}

function AddMemberDialog({
  holderId,
  last4,
  family,
  onClose,
}: {
  holderId: string;
  last4: string;
  family: Family;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const schema = useMemo(() => memberFormSchema(family.today), [family.today]);
  // One key per filled-in form: a retry after a lost answer is answered from the first save.
  const [idempotencyKey] = useState(newIdempotencyKey);
  const [code, setCode] = useState<ConsentCode | null>(null);
  const form = useForm<MemberForm>({
    resolver: zodResolver(schema),
    defaultValues: {
      full_name: "",
      date_of_birth: "",
      sex: undefined,
      relationship: "",
      consent_method: "verbal",
      verbal_consent_recorded: false,
      code: "",
    },
  });
  const [dateOfBirth, method] = useWatch({ control: form.control, name: ["date_of_birth", "consent_method"] });
  const minor = /^\d{4}-\d{2}-\d{2}$/.test(dateOfBirth) && isMinorOn(dateOfBirth, family.today);
  const notice = family.consent_texts.find((text) => text.kind === (minor ? "guardian_consent" : "consent_text"));
  const offered = family.relationships.filter((row) => row.code !== "self" || !family.members.some((m) => m.relationship === "self"));

  const send = useMutation({ mutationFn: () => sendConsentCode(holderId), onSuccess: setCode });
  const add = useMutation({
    mutationFn: (values: MemberForm) => {
      const consent: DeskConsent =
        values.consent_method === "verbal"
          ? { consent_method: "verbal", verbal_consent_recorded: true }
          : { consent_method: "otp", challenge_id: code?.challenge_id ?? "", code: values.code };
      return addMember(
        holderId,
        {
          full_name: values.full_name,
          date_of_birth: values.date_of_birth,
          sex: values.sex,
          relationship: values.relationship as Member["relationship"],
          notice_version_id: notice?.notice_version_id ?? "",
        },
        consent,
        idempotencyKey,
      );
    },
    onSuccess: async (member) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.family(holderId) });
      notify({ tone: "success", title: `${member.full_name} added to the family` });
      onClose();
    },
    onError: (error) => {
      if (!isApiError(error)) return;
      for (const problem of error.fieldProblems) {
        const field = problem.pointer.replace(/^\//, "");
        if (field in form.getValues()) form.setError(field as keyof MemberForm, { type: "server", message: problem.message });
      }
    },
  });

  const e = form.formState.errors;
  const problem = addMemberProblem(add.error, family.members);
  const noText = notice === undefined;

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Add a family member</DialogTitle>
          <DialogDescription>To the mobile number ending {last4}. The holder of the number must agree.</DialogDescription>
        </DialogHeader>
        <form noValidate onSubmit={form.handleSubmit((values) => add.mutate(values))} className="space-y-4">
          <Field data-invalid={!!e.full_name}>
            <FieldLabel htmlFor="member-name">Full name</FieldLabel>
            <Input id="member-name" autoComplete="off" aria-invalid={!!e.full_name} {...form.register("full_name")} />
            <FieldError errors={[e.full_name]} />
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field data-invalid={!!e.date_of_birth}>
              <FieldLabel htmlFor="member-dob">Date of birth</FieldLabel>
              <Input id="member-dob" type="date" max={family.today} aria-invalid={!!e.date_of_birth} {...form.register("date_of_birth")} />
              <FieldError errors={[e.date_of_birth]} />
            </Field>
            <Field data-invalid={!!e.sex}>
              <FieldLabel htmlFor="member-sex">Sex</FieldLabel>
              <Controller
                control={form.control}
                name="sex"
                render={({ field }) => (
                  <Select value={field.value ?? ""} onValueChange={field.onChange}>
                    <SelectTrigger id="member-sex" aria-invalid={!!e.sex}>
                      <SelectValue placeholder="Choose" />
                    </SelectTrigger>
                    <SelectContent>
                      {SEXES.map((sex) => (
                        <SelectItem key={sex} value={sex}>
                          {SEX_NAMES[sex]}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              />
              <FieldError errors={[e.sex]} />
            </Field>
          </div>
          <Field data-invalid={!!e.relationship}>
            <FieldLabel htmlFor="member-relationship">Relationship to the holder</FieldLabel>
            <Controller
              control={form.control}
              name="relationship"
              render={({ field }) => (
                <Select value={field.value} onValueChange={field.onChange}>
                  <SelectTrigger id="member-relationship" aria-invalid={!!e.relationship}>
                    <SelectValue placeholder="Choose" />
                  </SelectTrigger>
                  <SelectContent>
                    {offered.map((row) => (
                      <SelectItem key={row.code} value={row.code}>
                        {row.label_en ?? RELATIONSHIP_NAMES[row.code]}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
            />
            <FieldError errors={[e.relationship]} />
          </Field>

          <section aria-labelledby="consent-heading" className="space-y-3 rounded-lg border p-4">
            <h3 id="consent-heading" className="font-medium">
              {minor ? "Guardian's consent" : "The holder's consent"}
            </h3>
            {noText ? (
              <p role="alert" className="text-body-sm text-destructive">
                The hospital has not published its consent text yet, so nobody can be added. Ask the data protection officer.
              </p>
            ) : (
              <>
                <p className="text-body-sm text-muted-foreground">
                  Read this to the holder (version {notice.version_no}):
                </p>
                <blockquote className="max-h-40 overflow-y-auto rounded-md bg-muted p-3 text-body-sm whitespace-pre-line">
                  {notice.body_text}
                </blockquote>
              </>
            )}
            <fieldset className="space-y-2">
              <legend className="text-body-sm font-medium">How did the holder agree?</legend>
              <label className="flex items-center gap-2 text-body-sm">
                <input type="radio" value="verbal" {...form.register("consent_method")} />
                Aloud, here at the counter
              </label>
              <label className="flex items-center gap-2 text-body-sm">
                <input type="radio" value="otp" {...form.register("consent_method")} />
                With a code sent to their phone
              </label>
            </fieldset>
            {method === "verbal" ? (
              <Field orientation="horizontal" data-invalid={!!e.verbal_consent_recorded}>
                <Controller
                  control={form.control}
                  name="verbal_consent_recorded"
                  render={({ field }) => (
                    <Checkbox id="verbal-consent" checked={field.value} onCheckedChange={(checked) => field.onChange(checked === true)} />
                  )}
                />
                <FieldLabel htmlFor="verbal-consent">The holder agreed aloud. My name is recorded with this consent.</FieldLabel>
                <FieldError errors={[e.verbal_consent_recorded]} />
              </Field>
            ) : (
              <div className="space-y-3">
                <Button type="button" variant="outline" disabled={send.isPending} onClick={() => send.mutate()}>
                  {send.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <MessageSquareText aria-hidden />}
                  {code ? "Send a new code" : "Send a code to the holder"}
                </Button>
                {code ? (
                  <p role="status" className="text-body-sm">
                    A code was sent by {code.channel === "sms" ? "SMS" : "WhatsApp"} to the number ending {code.destination_last4}.
                  </p>
                ) : null}
                <InlineError error={send.error} title="The code was not sent" />
                <Field data-invalid={!!e.code}>
                  <FieldLabel htmlFor="consent-code">Code from the holder&apos;s phone</FieldLabel>
                  <Input
                    id="consent-code"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    maxLength={6}
                    disabled={!code}
                    aria-invalid={!!e.code}
                    {...form.register("code")}
                  />
                  <FieldError errors={[e.code]} />
                </Field>
              </div>
            )}
          </section>

          {problem ? (
            <p role="alert" className="rounded-lg border border-l-4 border-l-destructive p-3 text-body-sm">
              {problem}
            </p>
          ) : (
            <InlineError error={add.error} title="The member was not added" fieldsMarked={Object.keys(e).length > 0} />
          )}
          <div className="flex flex-wrap justify-end gap-2">
            <Button type="button" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={add.isPending || noText || (method === "otp" && !code)}>
              {add.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <UserPlus aria-hidden />}
              Add member
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
