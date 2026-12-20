import { z } from "zod";

import { apiRequest, apiRequestNoContent, apiRequestWithEtag } from "./staff-client";

/*
 * Organisation: branches (E01-S01, E01-S02), departments (E01-S03) and holidays, as backend LLD 7.3 answers
 * them. Versions travel as ETags: `"<version>"`, so a list row's version is enough for If-Match.
 */

export const versionTag = (version: number) => `"${version}"`;

export const orgBranchSchema = z.object({
  id: z.string(),
  code: z.string(),
  name: z.string(),
  kind: z.string(),
  address: z.string(),
  city: z.string().nullable(),
  state_code: z.string().nullable(),
  pincode: z.string().nullable(),
  phone: z.string(),
  timezone: z.string().nullable(),
  hfr_id: z.string().nullable(),
  status: z.string(),
  went_live_at: z.string().nullable(),
  patient_channels_paused: z.boolean(),
  version: z.number().int(),
});
export type OrgBranch = z.infer<typeof orgBranchSchema>;

export type NewBranch = {
  code: string;
  name: string;
  kind: "hospital" | "clinic" | "satellite" | "diagnostic_centre";
  address: string;
  city: string;
  state_code: string;
  pincode: string;
  phone: string;
};

export const getBranches = (signal?: AbortSignal) =>
  apiRequest("/branches", z.object({ items: z.array(orgBranchSchema) }), { signal });

export const getBranch = (branchId: string, signal?: AbortSignal) =>
  apiRequestWithEtag(`/branches/${encodeURIComponent(branchId)}`, orgBranchSchema, { signal });

/** Only the fields that changed; If-Match carries the version that was read, so 412 means someone else saved. */
export type BranchChange = Partial<Omit<NewBranch, "kind">> & { timezone?: string; hfr_id?: string };

export const updateBranch = (branchId: string, change: BranchChange, etag: string) =>
  apiRequestWithEtag(`/branches/${encodeURIComponent(branchId)}`, orgBranchSchema, {
    method: "PATCH",
    body: change,
    ifMatch: etag,
  });

export const createBranch = (input: NewBranch, idempotencyKey: string) =>
  apiRequest("/branches", orgBranchSchema, { method: "POST", body: input, idempotencyKey });

/** Activation may be refused with GOLIVE_CHECKLIST_INCOMPLETE (`open_items`); deactivation with
 * BRANCH_HAS_FUTURE_APPOINTMENTS (`count`). */
export const setBranchActive = (branchId: string, active: boolean) =>
  apiRequest(`/branches/${encodeURIComponent(branchId)}/${active ? "activate" : "deactivate"}`, orgBranchSchema, {
    method: "POST",
  });

export const departmentSchema = z.object({
  id: z.string(),
  code: z.string(),
  name: z.string(),
  specialty_code: z.string().nullable(),
  is_emergency: z.boolean(),
  status: z.string(),
  branch_ids: z.array(z.string()),
  doctor_count: z.number().int(),
  missing_languages: z.array(z.string()),
  version: z.number().int(),
});
export type Department = z.infer<typeof departmentSchema>;

export const departmentCatalogueSchema = z.object({
  items: z.array(departmentSchema),
  starter: z.array(z.object({ code: z.string(), name: z.string() })),
});
export type DepartmentCatalogue = z.infer<typeof departmentCatalogueSchema>;

export const unmatchedDoctorSchema = z.object({ doctor_id: z.string(), doctor_name: z.string(), specialty: z.string() });
export type UnmatchedDoctor = z.infer<typeof unmatchedDoctorSchema>;

export const getDepartments = (signal?: AbortSignal) => apiRequest("/departments", departmentCatalogueSchema, { signal });

export const createDepartment = (input: { specialty_code: string; branch_ids: string[] }, idempotencyKey: string) =>
  apiRequest("/departments", departmentSchema, { method: "POST", body: input, idempotencyKey });

export const updateDepartment = (
  department: Pick<Department, "id" | "version">,
  change: { name?: string; branch_ids?: string[]; status?: "active" | "inactive" },
) =>
  apiRequest(`/departments/${encodeURIComponent(department.id)}`, departmentSchema, {
    method: "PATCH",
    body: change,
    ifMatch: versionTag(department.version),
  });

/** Refused with DEPARTMENT_IN_USE while doctors or appointments use it; deactivating is the way then. */
export const deleteDepartment = (departmentId: string) =>
  apiRequestNoContent(`/departments/${encodeURIComponent(departmentId)}`, { method: "DELETE" });

export const getMappingReview = (signal?: AbortSignal) =>
  apiRequest("/departments/mapping-review", z.object({ items: z.array(unmatchedDoctorSchema) }), { signal });

export const linkDoctorToDepartment = (departmentId: string, doctorId: string) =>
  apiRequest(`/departments/${encodeURIComponent(departmentId)}/doctors`, departmentSchema, {
    method: "POST",
    body: { doctor_id: doctorId },
  });

export const holidaySchema = z.object({
  id: z.string(),
  branch_id: z.string().nullable(),
  date: z.string(),
  name: z.string(),
  kind: z.enum(["closed", "reduced_hours"]),
  open_from: z.string().nullable(),
  open_to: z.string().nullable(),
});
export type Holiday = z.infer<typeof holidaySchema>;

export type NewHoliday = {
  branch_id: string | null;
  date: string;
  name: string;
  kind: "closed" | "reduced_hours";
  open_from: string | null;
  open_to: string | null;
};

export const getHolidays = (from: string, to: string, signal?: AbortSignal) =>
  apiRequest("/holidays", z.object({ items: z.array(holidaySchema) }), { query: { from, to }, signal });

export const addHoliday = (input: NewHoliday) => apiRequest("/holidays", holidaySchema, { method: "POST", body: input });

export const removeHoliday = (holidayId: string) =>
  apiRequestNoContent(`/holidays/${encodeURIComponent(holidayId)}`, { method: "DELETE" });
