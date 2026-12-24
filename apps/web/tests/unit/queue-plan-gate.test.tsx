import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { CheckInPage } from "@/features/queue/check-in-page";
import { sessionSchema, type Session } from "@/lib/api/schemas";

import { jsonResponse, sessionBody, stubFetch, type StubbedCall } from "./helpers";
import { renderWithProviders } from "./render";

const current: Session = sessionSchema.parse({ ...sessionBody("receptionist"), entitlements: ["F19"] });
vi.mock("@/lib/session", () => ({ useSession: () => ({ data: current }) }));

/* E05-S06-AC1 on /queue: outside the plan the screen says so and asks the queue API for nothing. */
describe("the OPD queue plan gate", () => {
  it("shows Not in your plan and sends no queue request when the plan has no F13", async () => {
    const { calls } = stubFetch((call: StubbedCall) => {
      if (call.url.startsWith("/api/v1/doctors")) return jsonResponse(200, { items: [] });
      throw new Error(`unexpected ${call.method} ${call.url}`);
    });
    renderWithProviders(<CheckInPage />);
    expect(await screen.findByRole("heading", { name: "Not in your plan" })).toBeTruthy();
    expect(screen.getByText("OPD queue isn't included in your hospital's plan.")).toBeTruthy();
    expect(screen.queryByLabelText("Branch")).toBeNull();
    expect(calls.some((call) => call.url.startsWith("/api/v1/queue"))).toBe(false);
  });
});
