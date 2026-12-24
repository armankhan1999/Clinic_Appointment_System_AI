import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RightsDesk } from "@/features/privacy/rights-desk";
import { daysLeft, deadlineLabel } from "@/lib/api/rights";
import { setCsrfToken } from "@/lib/api/staff-client";

import { errorEnvelope, jsonResponse, stubFetch, type StubbedCall } from "./helpers";
import { renderWithProviders } from "./render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/compliance/rights",
  useSearchParams: () => new URLSearchParams(),
}));

/* E02-S04-T04: the 90-day clock counts on the server's time, and a decision goes out against the ETag read. */

const DAY = 86_400_000;
const at = (ms: number) => new Date(ms).toISOString();

function request(now: number, overrides: Record<string, unknown> = {}) {
  return {
    id: "rr-1",
    reference: "RR-7KQ2M9",
    kind: "erasure",
    channel: "desk",
    status: "verified",
    person_id: "p-1",
    account_holder_id: "h-1",
    received_at: at(now - 80 * DAY),
    due_at: at(now + 10 * DAY - 3_600_000),
    target_at: at(now - 50 * DAY),
    escalation_level: 2,
    events: [{ event: "logged", actor: "staff:u-1", note: null, created_at: at(now - 80 * DAY) }],
    linked_holders: [],
    ...overrides,
  };
}

describe("the rights clock", () => {
  it("counts whole days and says when a request is due or late", () => {
    const now = new Date("2030-01-10T06:00:00Z");
    expect(daysLeft("2030-01-12T05:00:00Z", now)).toBe(2);
    expect(deadlineLabel("2030-01-11T06:00:00Z", now)).toBe("1 day left");
    expect(deadlineLabel("2030-01-10T05:00:00Z", now)).toBe("Due today");
    expect(deadlineLabel("2030-01-07T05:00:00Z", now)).toBe("Overdue by 3 days");
  });

  it("uses the server's clock, not a device clock that runs behind", async () => {
    const device = Date.now();
    const server = device + 5 * DAY; // the device is five days slow
    stubFetch((call: StubbedCall) => {
      if (call.url.startsWith("/api/v1/rights-requests?")) {
        return jsonResponse(200, { items: [request(device)], page: 1, page_size: 25, total: 1, server_time: at(server) });
      }
      throw new Error(`unexpected ${call.url}`);
    });
    renderWithProviders(<RightsDesk />);
    expect(await screen.findByText("5 days left")).toBeTruthy();
    expect(screen.queryByText("10 days left")).toBeNull();
  });
});

describe("deciding a request", () => {
  beforeEach(() => setCsrfToken("tok"));
  const setup = (decide: () => Response) => {
    const now = Date.now();
    return stubFetch((call: StubbedCall) => {
      if (call.url.startsWith("/api/v1/rights-requests?")) {
        return jsonResponse(200, { items: [request(now)], page: 1, page_size: 25, total: 1, server_time: at(now) });
      }
      if (call.url === "/api/v1/rights-requests/rr-1" && call.method === "GET") {
        return jsonResponse(200, request(now), { ETag: '"4"' });
      }
      if (call.url === "/api/v1/rights-requests/rr-1/decide") return decide();
      throw new Error(`unexpected ${call.method} ${call.url}`);
    });
  };

  const reject = async () => {
    renderWithProviders(<RightsDesk />);
    fireEvent.click(await screen.findByRole("button", { name: /Open RR-7KQ2M9/ }));
    fireEvent.click(await screen.findByLabelText("Reject"));
    fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: "Records must be kept for three years." } });
    fireEvent.click(screen.getByRole("button", { name: "Reject the request" }));
  };

  it("sends the reason against the version read", async () => {
    const { calls } = setup(() => jsonResponse(200, request(Date.now(), { status: "rejected" }), { ETag: '"5"' }));
    await reject();
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/decide"))).toBe(true));
    const sent = calls.find((c) => c.url.endsWith("/decide"));
    expect(sent?.method).toBe("POST");
    expect(sent?.headers["if-match"]).toBe('"4"');
    expect(sent?.body).toEqual({ decision: "rejected", reason: "Records must be kept for three years.", correction: null });
  });

  it("asks for a fresh sign-in when the server wants one, and says nothing changed", async () => {
    setup(() => jsonResponse(401, errorEnvelope("STEP_UP_REQUIRED", "Please sign in again to decide this request.")));
    await reject();
    expect(await screen.findByText("This change needs a fresh sign-in")).toBeTruthy();
  });
});
