import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SessionGate } from "@/components/session-gate";
import { leaveTo } from "@/lib/leave";

import { jsonResponse, renderConsole, stubFetch, unauthenticated } from "./helpers";

vi.mock("@/lib/leave", () => ({ leaveTo: vi.fn() }));

const SECRET = "Every hospital's details";
const renderGate = () =>
  renderConsole(
    <SessionGate>
      <p>{SECRET}</p>
    </SessionGate>,
  );

beforeEach(() => {
  vi.mocked(leaveTo).mockReset();
  window.history.replaceState(null, "", "/tenants?page=2");
});

describe("SessionGate (P3-S08-AC1: no console page without a confirmed operator session)", () => {
  it("shows nothing of the page while the API has not answered", () => {
    const calls = stubFetch([new Promise<Response>(() => {})]);
    renderGate();

    expect(screen.getByRole("status").textContent).toContain("Checking your session");
    expect(screen.queryByText(SECRET)).toBeNull();
    expect(calls).toEqual([{ url: "/api/ops/v1/auth/me", method: "GET", csrf: null }]);
  });

  it("shows the page once the operations API confirms the session", async () => {
    stubFetch([jsonResponse(200, { csrf_token: "csrf-1" })]);
    renderGate();

    expect(await screen.findByText(SECRET)).toBeTruthy();
    expect(leaveTo).not.toHaveBeenCalled();
  });

  it("leaves for the sign-in page on a 401 and remembers where the operator was", async () => {
    stubFetch([unauthenticated()]);
    renderGate();

    await waitFor(() => expect(leaveTo).toHaveBeenCalledWith("/login?next=%2Ftenants%3Fpage%3D2"));
    expect(screen.queryByText(SECRET)).toBeNull();
  });

  it.each([
    ["the API does not exist or hides the route", () => jsonResponse(404, { error: { code: "NOT_FOUND", message: "x" } })],
    ["this person is not an operator", () => jsonResponse(403, { error: { code: "FORBIDDEN", message: "x" } })],
    ["the answer is not a session", () => jsonResponse(200, { user: "someone" })],
    ["the answer is an HTML page", () => new Response("<html></html>", { status: 200 })],
  ])("stays closed when %s", async (_name, answer) => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    stubFetch([answer()]);
    renderGate();

    expect((await screen.findByRole("alert")).textContent).toContain("We couldn't confirm your session");
    expect(screen.getByRole("link", { name: "Go to the sign-in page" }).getAttribute("href")).toBe("/login");
    expect(screen.queryByText(SECRET)).toBeNull();
  });

  it("shows the support reference and opens after a successful retry", async () => {
    stubFetch([
      jsonResponse(403, { error: { code: "FORBIDDEN", message: "x", request_id: "req-77" } }),
      jsonResponse(200, { csrf_token: "csrf-1" }),
    ]);
    renderGate();

    expect((await screen.findByRole("alert")).textContent).toContain("req-77");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(SECRET)).toBeTruthy();
  });

  it("closes a page that was open when a later check says the session has ended", async () => {
    stubFetch([jsonResponse(200, { csrf_token: "csrf-1" }), unauthenticated()]);
    renderGate();
    await screen.findByText(SECRET);

    // What TanStack Query does when the operator comes back to the tab.
    vi.spyOn(Date, "now").mockReturnValue(Date.now() + 10 * 60_000);
    fireEvent(document, new Event("visibilitychange", { bubbles: true }));

    await waitFor(() => expect(leaveTo).toHaveBeenCalled());
    expect(screen.queryByText(SECRET)).toBeNull();
  });
});
