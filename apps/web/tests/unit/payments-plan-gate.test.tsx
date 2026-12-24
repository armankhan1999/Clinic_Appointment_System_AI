import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PaymentsPlanGate } from "@/features/payments/plan-gate";
import { sessionSchema, type Session } from "@/lib/api/schemas";
import { FEATURES } from "@/lib/entitlements";

import { sessionBody } from "./helpers";
import { renderWithProviders } from "./render";

let current: Session | undefined;
vi.mock("@/lib/session", () => ({ useSession: () => ({ data: current }) }));

const session = (entitlements: string[]) =>
  sessionSchema.parse({ ...sessionBody("admin"), entitlements });

/* E05-S06-AC1 on the payments pages: outside the plan they say so and ask the API for nothing. */
describe("the payments plan gate", () => {
  beforeEach(() => {
    current = undefined;
  });

  it("shows Not in your plan, without the page, when the plan has no payments", () => {
    current = session([FEATURES.queue]);
    renderWithProviders(
      <PaymentsPlanGate feature="Refunds">
        <p>refunds page</p>
      </PaymentsPlanGate>,
    );
    expect(screen.getByRole("heading", { name: "Not in your plan" })).toBeTruthy();
    expect(screen.getByText("Refunds isn't included in your hospital's plan.")).toBeTruthy();
    expect(screen.queryByText("refunds page")).toBeNull();
  });

  it("shows the page when the plan includes payments", () => {
    current = session([FEATURES.payments]);
    renderWithProviders(
      <PaymentsPlanGate feature="Refunds">
        <p>refunds page</p>
      </PaymentsPlanGate>,
    );
    expect(screen.getByText("refunds page")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Not in your plan" })).toBeNull();
  });
});
