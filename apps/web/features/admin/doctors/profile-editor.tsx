"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, DoorOpen, LoaderCircle, Save, Send, ShieldAlert, ShieldCheck, Sparkles } from "lucide-react";
import { useState, type FormEvent } from "react";
import { z } from "zod";

import { ErrorState, InlineError, LoadingState } from "@/components/states";
import { Pill } from "@/components/status";
import { useToast } from "@/components/toaster";
import {
  checkDoctorRegistration,
  draftDoctorBio,
  getBranches,
  getDoctorProfile,
  publishDoctorProfile,
  setDoctorRoom,
  updateDoctorProfile,
  type BioDraft,
  type DoctorProfile,
  type DoctorProfileChange,
} from "@/lib/api/org";
import { ROOM_PATTERN } from "@/lib/api/displays";
import { formatLongDate } from "@/lib/dates";
import { can } from "@/lib/permissions";
import { queryKeys } from "@/lib/query";
import { useSession } from "@/lib/session";
import { isApiError } from "@slotsense/api-client/errors";
import { Button } from "@slotsense/ui/button";
import { Field, FieldDescription, FieldLabel } from "@slotsense/ui/field";
import { Input } from "@slotsense/ui/input";
import { Textarea } from "@slotsense/ui/textarea";

type TextField = "specialty" | "qualifications" | "registration_council" | "registration_number" | "hpr_id";

const TEXT_FIELDS: { name: TextField; label: string; max: number; hint?: string; required?: boolean }[] = [
  { name: "specialty", label: "Specialty", max: 120, required: true },
  { name: "qualifications", label: "Qualifications", max: 300, hint: "For example: MBBS, MS (Orthopaedics)" },
  { name: "registration_council", label: "Medical council", max: 120, hint: "For example: Karnataka Medical Council" },
  { name: "registration_number", label: "Council registration number", max: 60 },
  { name: "hpr_id", label: "HPR ID", max: 64, hint: "Healthcare Professionals Registry ID" },
];
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const STATUS_LABEL: Record<DoctorProfile["status"], string> = {
  draft: "Draft: not shown to patients",
  pending_approval: "Waiting for approval",
  published: "Published",
  unpublished: "Not shown to patients",
};

/** The 422 field errors keyed by the last part of `errors[].pointer`, such as `/languages/0` -> languages. */
function fieldErrors(error: unknown): Record<string, string> {
  if (!isApiError(error) || error.status !== 422) return {};
  const marked: Record<string, string> = {};
  for (const problem of error.fieldProblems) {
    const name = problem.pointer.split("/").find((part) => part && !/^\d+$/.test(part) && part !== "body");
    if (name && !marked[name]) marked[name] = problem.message;
  }
  return marked;
}

const segregation = (error: unknown) => isApiError(error) && error.code === "SEGREGATION_OF_DUTIES";

const FIELD_LABEL: Record<string, string> = { "/specialty": "Specialty", "/qualifications": "Qualifications", "/bio": "Bio" };
const claimSchema = z.array(z.object({ pointer: z.string(), phrase: z.string(), rule: z.string() }));

/** The banned claims a refused publish names (E09-S06-AC1): the words as written, where, and the rule. */
function BannedClaims({ error }: { error: unknown }) {
  if (!isApiError(error) || error.status !== 422) return null;
  const claims = claimSchema.safeParse(error.details.claims);
  const reasons = new Map(error.fieldProblems.map((problem) => [problem.pointer, problem.message]));
  if (!claims.success || claims.data.length === 0) return null;
  return (
    <div role="alert" className="rounded-xl border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3 text-sm">
      <p className="font-semibold">Remove these claims before publishing</p>
      <ul className="mt-1 list-disc space-y-1 pl-5">
        {claims.data.map((claim) => (
          <li key={`${claim.pointer}-${claim.phrase}`}>
            <mark className="rounded bg-transparent font-semibold underline decoration-2">“{claim.phrase}”</mark> in{" "}
            {FIELD_LABEL[claim.pointer] ?? "the profile"}: {reasons.get(claim.pointer)}
          </li>
        ))}
      </ul>
    </div>
  );
}

const BIO_MAX = 1500;

/**
 * The bio (E09-S05): an AI draft from the profile's fields only fills the box for the admin to edit; it is
 * saved with the profile and shown to patients, labelled AI-assisted, only after someone else publishes it.
 * Removing the label is its own choice, saved and published like any other change.
 */
function BioField({ profile, editable, error }: { profile: DoctorProfile; editable: boolean; error?: string }) {
  const [bio, setBio] = useState(profile.bio ?? "");
  const [draft, setDraft] = useState<BioDraft | null>(null);
  const [key, setKey] = useState(() => crypto.randomUUID());
  const ask = useMutation({
    mutationFn: () => draftDoctorBio(profile.id, key),
    onSuccess: (found) => {
      setDraft(found);
      setBio(found.en);
      setKey(crypto.randomUUID());
    },
    onError: () => setKey(crypto.randomUUID()),
  });
  const note = error ?? "At most 120 words, facts only. Saving needs approval by someone else before patients see it.";
  return (
    <Field className="sm:col-span-2" data-invalid={error ? true : undefined}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <FieldLabel htmlFor="profile-bio">
          Bio <span className="text-muted-foreground">(optional)</span>
        </FieldLabel>
        {editable ? (
          <Button type="button" variant="outline" size="sm" disabled={ask.isPending} onClick={() => ask.mutate()}>
            {ask.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Sparkles aria-hidden />}
            Draft bio
          </Button>
        ) : null}
      </div>
      <Textarea
        id="profile-bio"
        name="bio"
        value={bio}
        onChange={(event) => setBio(event.target.value)}
        maxLength={BIO_MAX}
        rows={5}
        aria-invalid={error ? true : undefined}
        aria-describedby="profile-bio-note"
      />
      <FieldDescription id="profile-bio-note" className={error ? "text-destructive" : undefined}>
        {note}
      </FieldDescription>
      {draft ? (
        <div className="rounded-xl border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3 text-sm" aria-live="polite">
          <p className="font-semibold">{draft.label}: check every fact before you save</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Button type="button" variant="outline" size="sm" onClick={() => setBio(draft.en)}>
              Use the English draft
            </Button>
            <Button type="button" variant="outline" size="sm" onClick={() => setBio(draft.hi)}>
              Use the Hindi draft
            </Button>
          </div>
        </div>
      ) : null}
      {profile.bio_ai_unmarked_at ? (
        <p className="text-body-sm text-muted-foreground" role="note">
          AI label removed {formatLongDate(profile.bio_ai_unmarked_at.slice(0, 10))}, since the last publish. The publisher checks that a person
          wrote this bio.
        </p>
      ) : null}
      {profile.bio_ai_assisted ? (
        <div className="space-y-1">
          {profile.bio ? <p className="text-body-sm text-muted-foreground">Patients see this bio labelled AI-assisted.</p> : null}
          {editable ? (
            <label className="flex items-center gap-2 text-body-sm">
              <input type="checkbox" name="remove_ai_label" value="yes" className="size-4 accent-primary" />
              Remove the AI-assisted label: a person wrote this bio
            </label>
          ) : null}
        </div>
      ) : null}
      <InlineError error={ask.error} title="Draft not available" />
    </Field>
  );
}

function ProfileForm({ profile, etag, editable }: { profile: DoctorProfile; etag: string; editable: boolean }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const branches = useQuery({ queryKey: queryKeys.orgBranches, queryFn: ({ signal }) => getBranches(signal) });
  const [stale, setStale] = useState(false);
  const save = useMutation({
    mutationFn: (change: DoctorProfileChange) => updateDoctorProfile(profile.id, change, etag),
    onSuccess: (saved) => {
      notify({ tone: "success", title: "Profile saved as a draft", description: "Someone else with publishing rights must publish it." });
      queryClient.setQueryData(queryKeys.doctorProfile(profile.id), saved);
    },
    onError: (error) => setStale(isApiError(error) && error.status === 412),
  });
  const marked = fieldErrors(save.error);
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const change: DoctorProfileChange = {};
    for (const field of TEXT_FIELDS) {
      const value = String(data.get(field.name) ?? "").trim();
      if (value !== (profile[field.name] ?? "")) change[field.name] = value;
    }
    const languages = String(data.get("languages") ?? "")
      .split(",")
      .map((tag) => tag.trim())
      .filter(Boolean);
    if (languages.join(",") !== profile.languages.join(",")) change.languages = languages;
    const branchIds = data.getAll("branch_ids").map(String).sort();
    if (branchIds.join(",") !== [...profile.branch_ids].sort().join(",")) change.branch_ids = branchIds;
    const bio = String(data.get("bio") ?? "").trim();
    if (bio !== (profile.bio ?? "")) change.bio = bio;
    if (data.get("remove_ai_label") === "yes") change.bio_ai_assisted = false;
    if (Object.keys(change).length > 0) save.mutate(change);
  };
  const branchName = (id: string) => branches.data?.items.find((branch) => branch.id === id)?.name ?? "A branch outside your list";

  return (
    <form onSubmit={submit} className="max-w-3xl space-y-4 rounded-xl border bg-card p-5" aria-describedby="profile-draft-note">
      <p id="profile-draft-note" className="text-body-sm text-muted-foreground">
        Saving makes this profile a draft. Patients see it again only after someone else publishes it.
      </p>
      <fieldset disabled={!editable || save.isPending} className="grid gap-4 sm:grid-cols-2">
        <legend className="sr-only">Doctor profile</legend>
        {TEXT_FIELDS.map((field) => (
          <Field key={field.name} data-invalid={marked[field.name] ? true : undefined}>
            <FieldLabel htmlFor={`profile-${field.name}`}>
              {field.label}
              {field.required ? null : <span className="text-muted-foreground"> (optional)</span>}
            </FieldLabel>
            <Input
              id={`profile-${field.name}`}
              name={field.name}
              defaultValue={profile[field.name] ?? ""}
              maxLength={field.max}
              required={field.required}
              aria-invalid={marked[field.name] ? true : undefined}
              aria-describedby={marked[field.name] || field.hint ? `profile-${field.name}-note` : undefined}
            />
            {marked[field.name] || field.hint ? (
              <FieldDescription id={`profile-${field.name}-note`} className={marked[field.name] ? "text-destructive" : undefined}>
                {marked[field.name] ?? field.hint}
              </FieldDescription>
            ) : null}
          </Field>
        ))}
        <Field data-invalid={marked.languages ? true : undefined}>
          <FieldLabel htmlFor="profile-languages">Languages</FieldLabel>
          <Input
            id="profile-languages"
            name="languages"
            defaultValue={profile.languages.join(", ")}
            aria-invalid={marked.languages ? true : undefined}
            aria-describedby="profile-languages-note"
          />
          <FieldDescription id="profile-languages-note" className={marked.languages ? "text-destructive" : undefined}>
            {marked.languages ?? "Language tags separated by commas, for example: en, hi, kn"}
          </FieldDescription>
        </Field>
        <BioField key={profile.version} profile={profile} editable={editable} error={marked.bio} />
        <fieldset className="sm:col-span-2" aria-describedby="profile-branches-note">
          <legend className="text-sm font-medium">Branches</legend>
          <p id="profile-branches-note" className="text-body-sm text-muted-foreground">
            OPD hours are set on the Weekly hours tab; a branch with hours cannot be removed here.
          </p>
          {branches.isPending ? (
            <p className="text-body-sm text-muted-foreground">Loading branches…</p>
          ) : branches.isError ? (
            <InlineError error={branches.error} title="Branches could not be loaded" />
          ) : (
            <ul className="mt-2 grid gap-2 sm:grid-cols-2">
              {branches.data.items
                .filter((branch) => branch.status !== "inactive" || profile.branch_ids.includes(branch.id))
                .map((branch) => (
                  <li key={branch.id}>
                    <label className="flex items-center gap-2 text-sm">
                      <input type="checkbox" name="branch_ids" value={branch.id} defaultChecked={profile.branch_ids.includes(branch.id)} className="size-4 accent-primary" />
                      {branch.name}
                    </label>
                  </li>
                ))}
            </ul>
          )}
        </fieldset>
      </fieldset>
      {stale ? (
        <div role="alert" className="rounded-xl border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3 text-sm">
          <p className="font-semibold">Changed by someone else</p>
          <p>Someone saved this profile while you were editing. Reload to see their version, then make your change again.</p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="mt-2"
            onClick={() => {
              setStale(false);
              save.reset();
              void queryClient.invalidateQueries({ queryKey: queryKeys.doctorProfile(profile.id) });
            }}
          >
            Reload
          </Button>
        </div>
      ) : (
        <InlineError error={save.error} title="The profile was not saved" fieldsMarked={Object.keys(marked).length > 0} />
      )}
      {editable ? (
        <Button type="submit" disabled={save.isPending}>
          {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
          Save as draft
        </Button>
      ) : (
        <p className="text-body-sm text-muted-foreground">You can view this profile. Changing it needs the doctor management permission.</p>
      )}
      {profile.opd_hours.length > 0 ? (
        <section aria-labelledby="profile-hours" className="border-t pt-4">
          <h3 id="profile-hours" className="text-sm font-semibold">
            OPD hours shown on the profile
          </h3>
          <ul className="mt-2 space-y-1 text-body-sm">
            {profile.opd_hours.map((hours) => (
              <li key={`${hours.branch_id}-${hours.weekday}-${hours.start}`}>
                {WEEKDAYS[hours.weekday]}, {hours.start.slice(0, 5)} to {hours.end.slice(0, 5)} at {branchName(hours.branch_id)}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </form>
  );
}

/** One branch's room (D-96): saved on its own, because it changes no patient-facing text and needs no publish. */
function RoomRow({ profile, branchId, branchName, room, editable }: { profile: DoctorProfile; branchId: string; branchName: string; room: string | null; editable: boolean }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const save = useMutation({
    mutationFn: (next: string | null) => setDoctorRoom(profile.id, branchId, next),
    onSuccess: (saved, next) => {
      notify({ tone: "success", title: next ? `Room ${next} saved` : "Room cleared", description: `For ${branchName}. Calls from now on show it.` });
      queryClient.setQueryData(queryKeys.doctorProfile(profile.id), saved);
    },
  });
  const id = `room-${branchId}`;
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const next = String(new FormData(event.currentTarget).get("room") ?? "").trim();
    if (next !== (room ?? "")) save.mutate(next || null);
  };
  return (
    <li>
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3" aria-label={`Room at ${branchName}`}>
        <Field className="w-56">
          <FieldLabel htmlFor={id}>{branchName}</FieldLabel>
          <Input
            id={id}
            name="room"
            defaultValue={room ?? ""}
            maxLength={20}
            pattern={ROOM_PATTERN}
            title={'Letters, digits, spaces, "/" and "-", starting with a letter or digit; at most 20.'}
            placeholder="For example: 14"
            disabled={!editable || save.isPending}
          />
        </Field>
        {editable ? (
          <Button type="submit" variant="outline" disabled={save.isPending}>
            {save.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Save aria-hidden />}
            Save room
          </Button>
        ) : null}
        <InlineError error={save.error} title="The room was not saved" className="basis-full" />
      </form>
    </li>
  );
}

/** Where the doctor sees patients at each branch; Call next shows it on the waiting-hall screens (E13-S04, D-96). */
function DoctorRooms({ profile, editable }: { profile: DoctorProfile; editable: boolean }) {
  const branches = useQuery({ queryKey: queryKeys.orgBranches, queryFn: ({ signal }) => getBranches(signal) });
  if (profile.rooms.length === 0) return null;
  const nameOf = (id: string) => branches.data?.items.find((branch) => branch.id === id)?.name ?? "Branch";
  return (
    <section aria-labelledby="doctor-rooms" className="max-w-3xl space-y-3 rounded-xl border bg-card p-5">
      <h2 id="doctor-rooms" className="flex items-center gap-2 text-title font-semibold">
        <DoorOpen aria-hidden className="size-5 text-muted-foreground" />
        Consultation rooms
      </h2>
      <p className="text-body-sm text-muted-foreground">
        The waiting-hall screens show this room when the doctor calls a patient. It is not shown on the profile and needs no publishing.
      </p>
      <ul className="space-y-3">
        {profile.rooms.map((each) => (
          <RoomRow key={`${each.branch_id}-${each.room ?? ""}`} profile={profile} branchId={each.branch_id} branchName={nameOf(each.branch_id)} room={each.room} editable={editable} />
        ))}
      </ul>
    </section>
  );
}

const stale = (error: unknown) => isApiError(error) && error.status === 412;

function Approval({ profile, etag, publisher }: { profile: DoctorProfile; etag: string; publisher: boolean }) {
  const queryClient = useQueryClient();
  const notify = useToast();
  const [register, setRegister] = useState("");
  const done = (title: string) => (saved: Awaited<ReturnType<typeof publishDoctorProfile>>) => {
    notify({ tone: "success", title });
    queryClient.setQueryData(queryKeys.doctorProfile(profile.id), saved);
  };
  const publish = useMutation({ mutationFn: () => publishDoctorProfile(profile.id, etag), onSuccess: done("Profile published") });
  const check = useMutation({
    mutationFn: () => checkDoctorRegistration(profile.id, register.trim(), etag),
    onSuccess: done("Registration check recorded"),
  });
  const reload = () => void queryClient.invalidateQueries({ queryKey: queryKeys.doctorProfile(profile.id) });
  const hasNumber = Boolean(profile.registration_number || profile.hpr_id);
  const ownEdit = profile.edited_by_you;

  return (
    <section aria-labelledby="profile-approval" className="max-w-3xl space-y-4 rounded-xl border bg-card p-5">
      <h3 id="profile-approval" className="text-base font-semibold">
        Approval
      </h3>
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <Pill tone={profile.status === "published" ? "booked" : "attention"}>{STATUS_LABEL[profile.status]}</Pill>
        {profile.published_at && profile.status === "published" ? <span>since {formatLongDate(profile.published_at.slice(0, 10))}</span> : null}
        {profile.registration_checked ? (
          <Pill tone="completed" icon={BadgeCheck}>
            Registration checked by the hospital
          </Pill>
        ) : null}
      </p>
      {profile.bio_ai_unmarked_at && profile.status !== "published" ? (
        <p className="flex items-start gap-2 text-body-sm font-medium" role="note">
          <ShieldAlert aria-hidden className="mt-0.5 size-4 shrink-0" />
          AI label removed since the last publish ({formatLongDate(profile.bio_ai_unmarked_at.slice(0, 10))}). Publish only if a person wrote
          this bio; patients then see it without the AI-assisted label.
        </p>
      ) : null}
      {profile.registration_checked && profile.registration_check_register ? (
        <p className="text-body-sm text-muted-foreground">
          Checked on {profile.registration_check_register}
          {profile.registration_checked_at ? `, ${formatLongDate(profile.registration_checked_at.slice(0, 10))}` : ""}. SlotSense AI does not
          check registration numbers itself.
        </p>
      ) : null}
      {!publisher ? (
        <p className="text-body-sm text-muted-foreground">Publishing and the registration check need the profile publishing permission.</p>
      ) : (
        <div className="space-y-4">
          {profile.status !== "published" && ownEdit ? (
            <p className="text-body-sm text-muted-foreground" role="note">
              You edited this profile since it was last published, so someone else with publishing rights must publish it.
            </p>
          ) : profile.status !== "published" ? (
            <div className="space-y-2">
              <Button type="button" onClick={() => publish.mutate()} disabled={publish.isPending}>
                {publish.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <Send aria-hidden />}
                Publish profile
              </Button>
              <BannedClaims error={publish.error} />
              {stale(publish.error) ? (
                <ChangedSinceOpened onReload={reload} />
              ) : (
                <InlineError
                  error={publish.error}
                  title={segregation(publish.error) ? "Someone else must publish this" : "The profile was not published"}
                  fieldsMarked={isApiError(publish.error) && publish.error.status === 422}
                />
              )}
            </div>
          ) : null}
          {hasNumber && !profile.registration_checked && profile.registration_entered_by_you ? (
            <p className="text-body-sm text-muted-foreground" role="note">
              You entered the name or part of this registration, or made the last change, so someone else with publishing rights must check it on
              the public register.
            </p>
          ) : hasNumber && !profile.registration_checked ? (
            <form
              className="space-y-2"
              onSubmit={(event) => {
                event.preventDefault();
                if (register.trim()) check.mutate();
              }}
            >
              <Field>
                <FieldLabel htmlFor="profile-register">Public register you checked the number on</FieldLabel>
                <Input
                  id="profile-register"
                  value={register}
                  onChange={(event) => setRegister(event.target.value)}
                  maxLength={200}
                  required
                  aria-describedby="profile-register-note"
                />
                <FieldDescription id="profile-register-note">
                  For example: NMC Indian Medical Register. Your name and the time are recorded.
                </FieldDescription>
              </Field>
              <Button type="submit" variant="outline" disabled={check.isPending || !register.trim()}>
                {check.isPending ? <LoaderCircle aria-hidden className="animate-spin" /> : <ShieldCheck aria-hidden />}
                Record registration check
              </Button>
              {stale(check.error) ? (
                <ChangedSinceOpened onReload={reload} />
              ) : (
                <InlineError
                  error={check.error}
                  title={segregation(check.error) ? "Someone else must check this number" : "The check was not recorded"}
                />
              )}
            </form>
          ) : null}
        </div>
      )}
    </section>
  );
}

/** An approval refused with 412: the reviewer approves only what they read, so they read the new version first. */
function ChangedSinceOpened({ onReload }: { onReload: () => void }) {
  return (
    <div role="alert" className="rounded-xl border border-l-4 border-l-status-attention-edge bg-status-attention-bg p-3 text-sm">
      <p className="font-semibold">Changed after you opened it</p>
      <p>This profile changed after you opened it. Reload it and review it again.</p>
      <Button type="button" variant="outline" size="sm" className="mt-2" onClick={onReload}>
        Reload
      </Button>
    </div>
  );
}

/** The doctor's profile (E09-S01): structured fields, the second-person publish and the registration check. */
export function ProfileEditor({ doctorId }: { doctorId: string }) {
  const session = useSession();
  const profile = useQuery({ queryKey: queryKeys.doctorProfile(doctorId), queryFn: ({ signal }) => getDoctorProfile(doctorId, signal) });
  if (profile.isPending) return <LoadingState label="Loading the profile" rows={5} />;
  if (profile.isLoadingError) {
    const missing = isApiError(profile.error) && profile.error.status === 404;
    return (
      <ErrorState
        what={missing ? "this profile: the doctor does not exist or works outside your branches" : "the profile"}
        error={profile.error}
        onRetry={missing ? undefined : () => profile.refetch()}
      />
    );
  }
  const { data, etag } = profile.data;
  return (
    <div className="space-y-4">
      <ProfileForm key={etag ?? String(data.version)} profile={data} etag={etag ?? `"${data.version}"`} editable={can(session.data, "doctors.manage")} />
      <Approval key={etag ?? String(data.version)} profile={data} etag={etag ?? `"${data.version}"`} publisher={can(session.data, "profile.publish")} />
      <DoctorRooms profile={data} editable={can(session.data, "doctors.manage")} />
    </div>
  );
}
