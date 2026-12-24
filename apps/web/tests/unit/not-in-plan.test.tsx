import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@slotsense/api-client/errors";

import { AppShell } from "@/components/app-shell";
import { ErrorState, NotInPlanState } from "@/components/states";
import { sessionSchema } from "@/lib/api/schemas";
import { FEATURES, hasFeature, isNotInPlan } from "@/lib/entitlements";

import { sessionBody } from "./helpers";
import { renderWithProviders } from "./render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/queue",
  useSearchParams: () => new URLSearchParams(),
}));

/* E05-S06-AC1: a feature outside the plan says "Not in your plan" with an upgrade request, not "Couldn't load". */

const notInPlan = (confirmed?: boolean) =>
  new ApiError({
    status: 403,
    code: "FEATURE_NOT_IN_PLAN",
    message: confirmed === false
      ? "We can't confirm right now that your hospital's plan includes OPD queue. Please try again in a few minutes."
      : "OPD queue is not included in your hospital's plan.",
    requestId: "req-plan-1",
    details: confirmed === undefined ? { feature: FEATURES.queue } : { feature: FEATURES.queue, confirmed },
  });

describe("features outside the plan", () => {
  it("the error state names the feature and offers no retry", () => {
    const retry = vi.fn();
    renderWithProviders(<ErrorState what="the queue" error={notInPlan(true)} onRetry={retry} />);
    expect(screen.getByRole("heading", { name: "Not in your plan" })).toBeTruthy();
    expect(screen.getByText("OPD queue is not included in your hospital's plan.")).toBeTruthy();
    expect(screen.getByText(/ask SlotSense AI support to upgrade your plan/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /try again/i })).toBeNull();
    expect(screen.queryByText(/Couldn.t load/)).toBeNull();
    expect(screen.getByText("req-plan-1")).toBeTruthy();
  });

  it("a body without `confirmed` is the plan's answer too", () => {
    expect(isNotInPlan(notInPlan())).toBe(true);
  });

  it("an outage that could not confirm the plan keeps the ordinary error and its retry", () => {
    renderWithProviders(<ErrorState what="the queue" error={notInPlan(false)} onRetry={vi.fn()} />);
    expect(isNotInPlan(notInPlan(false))).toBe(false);
    expect(screen.getByText("Couldn't load the queue")).toBeTruthy();
    expect(screen.getByRole("button", { name: /try again/i })).toBeTruthy();
    expect(screen.queryByText("Not in your plan")).toBeNull();
  });

  it("a page can show the state from the session alone, by the name staff know", () => {
    renderWithProviders(<NotInPlanState feature="Payments" />);
    expect(screen.getByText("Payments isn't included in your hospital's plan.")).toBeTruthy();
  });

  it("reads the session's switches by code", () => {
    const session = { entitlements: [FEATURES.departments] };
    expect(hasFeature(session, FEATURES.departments)).toBe(true);
    expect(hasFeature(session, FEATURES.queue)).toBe(false);
  });
});

describe("the sidebar", () => {
  const session = (entitlements: string[]) => {
    const body = sessionBody("admin");
    return sessionSchema.parse({
      ...body,
      permissions: [...body.permissions, "queue.read", "payments.read", "payments.rules.read"],
      entitlements,
    });
  };
  const gated = ["OPD check-in", "Payments", "Payment settings"];

  it("hides every item whose feature is outside the plan, the same way for each (P2-S07-AC1)", () => {
    renderWithProviders(
      <AppShell session={session([])}>
        <p>page</p>
      </AppShell>,
    );
    for (const label of gated) expect(screen.queryByRole("link", { name: label })).toBeNull();
    expect(screen.getAllByRole("link", { name: "Today" }).length).toBeGreaterThan(0);
  });

  it("shows them when the plan includes the feature", () => {
    renderWithProviders(
      <AppShell session={session([FEATURES.queue, FEATURES.payments])}>
        <p>page</p>
      </AppShell>,
    );
    for (const label of gated) expect(screen.getAllByRole("link", { name: label }).length).toBeGreaterThan(0);
  });
});
