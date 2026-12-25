import { QueryClient } from "@tanstack/react-query";

import { isApiError } from "@slotsense/api-client/errors";

/** Schedule and attention refresh often enough that new bot bookings appear within a minute (E6-S2-AC2). */
export const LIVE_REFRESH_MS = 30_000;

export const queryKeys = {
  session: ["session"] as const,
  clinicToday: ["clinic-today"] as const,
  schedule: (date: string) => ["schedule", date] as const,
  queue: (branchId: string, doctorId: string) => ["queue", branchId, doctorId] as const,
  displays: (branchId: string) => ["displays", branchId] as const,
  scheduleAll: ["schedule"] as const,
  attention: ["attention"] as const,
  moveTargets: (ticketId: string) => ["move-targets", ticketId] as const,
  doctors: (filter: "active" | "all") => ["doctors", filter] as const,
  doctorsAll: ["doctors"] as const,
  availability: (doctorId: string, date: string) => ["availability", doctorId, date] as const,
  availabilityAll: ["availability"] as const,
  patientsByPhone: (phone: string) => ["patients", phone] as const,
  weeklySchedule: (doctorId: string) => ["weekly-schedule", doctorId] as const,
  leaves: (doctorId: string) => ["leaves", doctorId] as const,
  doctorProfile: (doctorId: string) => ["doctor-profile", doctorId] as const,
  faq: ["faq"] as const,
  settings: ["settings"] as const,
  audit: (filters: Record<string, unknown>) => ["audit", filters] as const,
  metrics: (weekStart: string) => ["metrics", weekStart] as const,
  staffUsers: ["staff-users"] as const,
  family: (holderId: string) => ["family", holderId] as const,
  person: (personId: string, before: string | null) => ["person", personId, before] as const,
  familySettings: ["family-settings"] as const,
  changeRequests: (cursor: string | null) => ["patient-change-requests", cursor] as const,
  changeRequestsAll: ["patient-change-requests"] as const,
  profileClaims: (cursor: string | null) => ["profile-claims", cursor] as const,
  profileClaimsAll: ["profile-claims"] as const,
  staff: ["staff"] as const,
  roles: ["roles"] as const,
  mySessions: ["my-sessions"] as const,
  staffSessions: (staffId: string) => ["staff-sessions", staffId] as const,
  orgBranches: ["org-branches"] as const,
  orgBranch: (branchId: string) => ["org-branches", branchId] as const,
  orgDepartments: ["org-departments"] as const,
  orgMappingReview: ["org-mapping-review"] as const,
  holidays: (year: string) => ["holidays", year] as const,
  holidaysAll: ["holidays"] as const,
  feeItems: ["fee-items"] as const,
  tenantSettings: ["tenant-settings"] as const,
  channelAccounts: ["channel-accounts"] as const,
  gatewayAccounts: ["payment-gateways"] as const,
  paymentRules: ["payment-rules"] as const,
  intents: (status: string) => ["payment-intents", status] as const,
  intentsAll: ["payment-intents"] as const,
  intent: (id: string) => ["payment-intent", id] as const,
  refunds: (status: string) => ["refund-requests", status] as const,
  refundsAll: ["refund-requests"] as const,
  reconciliationRuns: ["reconciliation-runs"] as const,
  reconciliationItems: (runId: string, status: string, category: string | null) =>
    ["reconciliation-items", runId, status, category] as const,
  reconciliationItemsAll: ["reconciliation-items"] as const,
  inbox: (status: string, mine: boolean) => ["inbox", status, mine] as const,
  inboxAll: ["inbox"] as const,
  conversation: (id: string) => ["conversation", id] as const,
  earliest: (departmentId: string, nearBranchId: string | null, language: string | null) =>
    ["availability-earliest", departmentId, nearBranchId, language] as const,
};

export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 15_000,
        refetchOnWindowFocus: true,
        // 4xx answers and contract mismatches will not fix themselves; only retry transport and 5xx failures.
        retry: (failureCount, error) => {
          if (isApiError(error) && (error.isClientError || error.code === "BAD_RESPONSE")) return false;
          return failureCount < 2;
        },
      },
      mutations: { retry: false },
    },
  });
}
