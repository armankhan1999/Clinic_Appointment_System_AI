import { vi } from "vitest";

export type StubbedCall = { url: string; method: string; headers: Record<string, string>; body: unknown };

export function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

/** GET /doctors/{id}/schedule for doctor d-1 at branch b-1 ("Main"), with its version as the ETag. */
export function rosterResponse(
  sessions: { weekday: number; start: string; end: string; slot_minutes: number }[],
  version = 3,
): Response {
  const body = {
    doctor_id: "d-1",
    version,
    branches: sessions.length ? [{ branch_id: "b-1", branch_name: "Main", managed_by_his: false, last_synced_at: null }] : [],
    sessions: sessions.map((each, index) => ({
      id: `s-${index}`,
      branch_id: "b-1",
      department_id: null,
      valid_from: null,
      valid_to: null,
      consult_mode: "in_person",
      source: "manual",
      ...each,
    })),
  };
  return jsonResponse(200, body, { ETag: `"${version}"` });
}

export function errorEnvelope(code: string, message: string, extra: { request_id?: string; details?: unknown } = {}) {
  return { error: { code, message, request_id: extra.request_id ?? "req-123", details: extra.details ?? {} } };
}

/**
 * Stubs global fetch with a queue of responses (or a router function) and records
 * every call so tests can assert on method, URL, headers and body.
 */
export function stubFetch(responder: Response[] | ((call: StubbedCall) => Response | Promise<Response>)) {
  const calls: StubbedCall[] = [];
  const queue = Array.isArray(responder) ? [...responder] : null;
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const headers: Record<string, string> = {};
    new Headers(init?.headers).forEach((value, key) => {
      headers[key.toLowerCase()] = value;
    });
    const call: StubbedCall = {
      url: String(input),
      method: init?.method ?? "GET",
      headers,
      body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined,
    };
    calls.push(call);
    if (queue) {
      const next = queue.shift();
      if (!next) throw new Error(`Unexpected fetch: ${call.method} ${call.url}`);
      return next;
    }
    return (responder as (c: StubbedCall) => Response | Promise<Response>)(call);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

// The permissions the app asks about, as the Phase 1 roles map to role templates (P3-S05-AC6).
const DESK_PERMISSIONS = ["appointments.read", "appointments.book"];
const ADMIN_PERMISSIONS = [
  ...DESK_PERMISSIONS,
  "analytics.read",
  "answers.manage",
  "audit.read",
  "doctors.manage",
  "doctors.schedule.manage",
  "settings.read",
  "staff.manage",
  "staff.read",
  "staff.roles.grant",
];

/** GET /auth/me of a Phase 1 account: one hospital, its role for the whole of it. */
export const sessionBody = (role: "receptionist" | "admin" = "receptionist", csrf = "csrf-1", id = "u-1") => ({
  user: { id, username: id === "u-1" ? "desk1" : id, display_name: id === "u-1" ? "Asha Desk" : id, role, active: true },
  csrf_token: csrf,
  tenant: { id: "t-1", name: "Sunrise Hospital" },
  tenants: [{ id: "t-1", name: "Sunrise Hospital" }],
  branches: [{ id: "b-1", name: "Main", departments: [] }],
  permissions: role === "admin" ? ADMIN_PERMISSIONS : DESK_PERMISSIONS,
  scopes: [{ role: role === "admin" ? "branch_admin" : "front_desk_executive", branch_id: null, department_id: null }],
  entitlements: [],
});
