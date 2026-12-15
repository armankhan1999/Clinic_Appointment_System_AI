import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConsoleShell } from "@/components/console-shell";
import { leaveTo } from "@/lib/leave";
import { setCsrfToken } from "@/lib/ops-client";

import { jsonResponse, renderConsole, stubFetch, unauthenticated } from "./helpers";

vi.mock("@/lib/leave", () => ({ leaveTo: vi.fn() }));

beforeEach(() => {
  vi.mocked(leaveTo).mockReset();
  setCsrfToken("csrf-1");
});

const signOut = () => {
  renderConsole(<ConsoleShell>content</ConsoleShell>);
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
};

describe("signing out", () => {
  it("ends the session on the server with the CSRF token, then leaves", async () => {
    const calls = stubFetch([new Response(null, { status: 204 })]);
    signOut();

    await waitFor(() => expect(leaveTo).toHaveBeenCalledWith("/login"));
    expect(calls).toEqual([{ url: "/api/ops/v1/auth/logout", method: "POST", csrf: "csrf-1" }]);
  });

  it("also leaves when the session had already ended", async () => {
    stubFetch([unauthenticated()]);
    signOut();
    await waitFor(() => expect(leaveTo).toHaveBeenCalledWith("/login"));
  });

  it("says so and stays when the server did not confirm it", async () => {
    stubFetch([jsonResponse(503, {})]);
    signOut();

    expect((await screen.findByRole("alert")).textContent).toContain("We couldn't confirm that you were signed out");
    expect(leaveTo).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Sign out" }).hasAttribute("disabled")).toBe(false);
  });
});
