"use client";

import { LockKeyhole, Plus, Trash2 } from "lucide-react";
import { useId } from "react";

import type { Assignment, RoleOption } from "@/lib/api/identity";
import type { Session } from "@/lib/api/schemas";
import { Button } from "@slotsense/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@slotsense/ui/select";

import {
  CHAIN_ROLE_REASON,
  branchOptions,
  canGive,
  departmentOptions,
  grantPlaces,
  placeName,
  sameAssignment,
  type PlaceOption,
} from "./role-rules";

/** One line of the editor. An empty role is a line the person has not filled in yet. */
export type RoleLine = Assignment & { key: string; locked: boolean };

const EVERY = "every"; // Radix Select does not take an empty value.

export function newLine(session: Session, roles: RoleOption[]): RoleLine {
  // Start at a branch this person may really give a role at, not at a choice the server refuses.
  const first = branchOptions(session, grantPlaces(session, roles, false)).find((each) => each.allowed && each.id !== null);
  return { key: crypto.randomUUID(), role: "", branch_id: first?.id ?? null, department_id: null, locked: false };
}

export const linesOf = (session: Session, roles: RoleOption[], assignments: Assignment[]): RoleLine[] =>
  assignments.map((each) => ({ ...each, key: crypto.randomUUID(), locked: !canGive(session, roles, each) }));

export const assignmentsOf = (lines: RoleLine[]): Assignment[] =>
  lines.map(({ role, branch_id, department_id }) => ({ role, branch_id, department_id }));

/** What is wrong with the list, in words, or null. */
export function problemWith(lines: RoleLine[]): string | null {
  if (lines.some((line) => line.role === "")) return "Choose a role on every line, or remove the line.";
  const repeated = lines.some((line, index) => lines.findIndex((each) => sameAssignment(each, line)) !== index);
  return repeated ? "The same role is listed twice for one place." : null;
}

function PlaceSelect({
  id,
  label,
  value,
  options,
  onChange,
}: {
  id: string;
  label: string;
  value: string | null;
  options: PlaceOption[];
  onChange: (id: string | null) => void;
}) {
  return (
    <div className="min-w-0 space-y-1.5">
      <label htmlFor={id} className="text-caption font-medium text-muted-foreground">
        {label}
      </label>
      <Select value={value ?? EVERY} onValueChange={(next) => onChange(next === EVERY ? null : next)}>
        <SelectTrigger id={id} className="w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {options.map((option) => (
            <SelectItem key={option.id ?? EVERY} value={option.id ?? EVERY} disabled={!option.allowed}>
              {option.name}
              {option.allowed ? null : <span className="text-caption"> (not yours to give)</span>}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

export function RoleEditor({
  session,
  roles,
  lines,
  onChange,
  problem,
}: {
  session: Session;
  roles: RoleOption[];
  lines: RoleLine[];
  onChange: (lines: RoleLine[]) => void;
  problem: string | null;
}) {
  const prefix = useId();
  const change = (key: string, next: Partial<Assignment>) =>
    onChange(lines.map((line) => (line.key === key ? { ...line, ...next } : line)));

  return (
    <fieldset className="space-y-3" aria-describedby={problem ? `${prefix}-problem` : undefined}>
      <legend className="text-body-sm font-semibold">Roles and where they count</legend>
      {lines.length === 0 ? (
        <p className="rounded-xl border border-dashed p-4 text-body-sm text-muted-foreground">
          No role. Without one this person can sign in but sees nothing.
        </p>
      ) : null}
      <ul className="space-y-3">
        {lines.map((line, index) => {
          const role = roles.find((each) => each.code === line.role);
          if (line.locked) {
            return (
              <li key={line.key} className="flex items-start gap-3 rounded-xl border bg-muted/50 p-3">
                <LockKeyhole aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                <div>
                  <p className="text-body-sm font-medium">{role?.name ?? line.role}</p>
                  <p className="text-caption text-muted-foreground">
                    {placeName(session, line)}. {role?.chain ? `${CHAIN_ROLE_REASON} or take it away.` : "You don't manage this branch, so it stays as it is."}
                  </p>
                </div>
              </li>
            );
          }
          const places = grantPlaces(session, roles, role?.chain ?? false);
          return (
            <li key={line.key} className="space-y-3 rounded-xl border p-3">
              <div className="flex items-end gap-2">
                <div className="min-w-0 flex-1 space-y-1.5">
                  <label htmlFor={`${prefix}-role-${line.key}`} className="text-caption font-medium text-muted-foreground">
                    Role {lines.length > 1 ? index + 1 : ""}
                  </label>
                  <Select value={line.role} onValueChange={(next) => change(line.key, { role: next })}>
                    <SelectTrigger id={`${prefix}-role-${line.key}`} className="w-full" aria-invalid={problem !== null && line.role === ""}>
                      <SelectValue placeholder="Choose a role" />
                    </SelectTrigger>
                    <SelectContent>
                      {roles.map((each) => (
                        <SelectItem key={each.code} value={each.code} disabled={!each.grantable}>
                          {each.name}
                          {each.grantable ? null : <span className="text-caption"> ({CHAIN_ROLE_REASON.toLowerCase()})</span>}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={`Remove ${role?.name ?? "this line"}`}
                  onClick={() => onChange(lines.filter((each) => each.key !== line.key))}
                >
                  <Trash2 aria-hidden />
                </Button>
              </div>
              {role ? <p className="text-caption text-muted-foreground">{role.description}</p> : null}
              <div className="grid gap-3 sm:grid-cols-2">
                <PlaceSelect
                  id={`${prefix}-branch-${line.key}`}
                  label="Branch"
                  value={line.branch_id}
                  options={branchOptions(session, places)}
                  onChange={(branch_id) => change(line.key, { branch_id, department_id: null })}
                />
                <PlaceSelect
                  id={`${prefix}-department-${line.key}`}
                  label="Department"
                  value={line.department_id}
                  options={departmentOptions(session, places, line.branch_id)}
                  onChange={(department_id) => change(line.key, { department_id })}
                />
              </div>
            </li>
          );
        })}
      </ul>
      {problem ? (
        <p id={`${prefix}-problem`} role="alert" className="text-body-sm text-destructive">
          {problem}
        </p>
      ) : null}
      <Button type="button" variant="outline" onClick={() => onChange([...lines, newLine(session, roles)])}>
        <Plus aria-hidden />
        Add a role
      </Button>
    </fieldset>
  );
}
