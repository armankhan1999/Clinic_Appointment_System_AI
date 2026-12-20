import type { Assignment, RoleOption } from "@/lib/api/identity";
import type { Branch, Session } from "@/lib/api/schemas";

/*
 * Who may give which role where, to disable choices with a reason before the server refuses them (P3-S05-AC4).
 * The same rule as backend identity/app/staff_directory.py; the server decides.
 */

type Place = { branch_id: string | null; department_id: string | null };

export const CHAIN_ROLE_REASON = "Only a chain admin can give this role";

function covers(mine: Place, theirs: Place): boolean {
  return (
    (mine.branch_id === null || mine.branch_id === theirs.branch_id) &&
    (mine.department_id === null || mine.department_id === theirs.department_id)
  );
}

/** The places where the signed-in person may give a role of this kind. */
export function grantPlaces(session: Session, roles: RoleOption[], chain: boolean): Place[] {
  const needed = chain ? "staff.roles.grant_all" : "staff.roles.grant";
  const holding = new Set(roles.filter((role) => role.permissions.includes(needed)).map((role) => role.code));
  return session.scopes.filter((scope) => holding.has(scope.role));
}

export function canGive(session: Session, roles: RoleOption[], wanted: Assignment): boolean {
  const role = roles.find((each) => each.code === wanted.role);
  return role !== undefined && grantPlaces(session, roles, role.chain).some((mine) => covers(mine, wanted));
}

export type PlaceOption = { id: string | null; name: string; allowed: boolean };

/** Whole hospital first, then the branches this person can see. */
export function branchOptions(session: Session, places: Place[]): PlaceOption[] {
  return [
    { id: null, name: "Whole hospital", allowed: places.some((mine) => mine.branch_id === null) },
    ...session.branches.map((branch) => ({
      id: branch.id,
      name: branch.name,
      allowed: places.some((mine) => mine.branch_id === null || mine.branch_id === branch.id),
    })),
  ];
}

export function departmentOptions(session: Session, places: Place[], branchId: string | null): PlaceOption[] {
  const allowed = (departmentId: string | null) =>
    places.some((mine) => covers(mine, { branch_id: branchId, department_id: departmentId }));
  return [
    { id: null, name: "All departments", allowed: allowed(null) },
    ...departmentsAt(session.branches, branchId).map(({ id, name }) => ({ id, name, allowed: allowed(id) })),
  ];
}

function departmentsAt(branches: Branch[], branchId: string | null): { id: string; name: string }[] {
  const here = branches.filter((branch) => branchId === null || branch.id === branchId).flatMap((branch) => branch.departments);
  const unique = new Map(here.map((department) => [department.id, department]));
  return [...unique.values()].sort((a, b) => a.name.localeCompare(b.name));
}

/** "Whitefield, Cardiology"; a place the person cannot see has no name for them. */
export function placeName(session: Session, place: Place): string {
  const branch = session.branches.find((each) => each.id === place.branch_id);
  const branchName = place.branch_id === null ? "Whole hospital" : (branch?.name ?? "Another branch");
  if (place.department_id === null) return branchName;
  const department = departmentsAt(session.branches, null).find((each) => each.id === place.department_id);
  return `${branchName}, ${department?.name ?? "another department"}`;
}

export const sameAssignment = (a: Assignment, b: Assignment) =>
  a.role === b.role && a.branch_id === b.branch_id && a.department_id === b.department_id;

/** Whether two lists hold the same roles, in any order. */
export const sameRoles = (a: Assignment[], b: Assignment[]) =>
  a.length === b.length && a.every((each) => b.some((other) => sameAssignment(each, other)));
