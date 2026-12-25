import { screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { lookAtInvitation } from "@/lib/api/identity";

import { renderWithProviders } from "./render";

vi.mock("@/lib/api/identity", () => ({
  lookAtInvitation: vi.fn(),
  acceptInvitation: vi.fn(),
}));

/* P3-S05: the invitation link carries its token behind "#"; the page takes it out of the address bar at once.
   In the browser, Next.js turns that address change into a router update that mounts the page again, so the token
   must outlive the first mount. */

const invitation = {
  hospital: "Test Hospital",
  display_name: "Test Admin",
  email: "admin@hospital.test",
  expires_at: "2030-01-09T04:00:00Z",
};

async function freshPage() {
  vi.resetModules();
  return (await import("@/features/auth/accept-invitation")).AcceptInvitation;
}

describe("AcceptInvitation", () => {
  beforeEach(() => {
    vi.mocked(lookAtInvitation).mockReset();
    vi.mocked(lookAtInvitation).mockResolvedValue(invitation);
  });

  it("keeps the link's token when the page mounts again after taking it out of the address bar", async () => {
    window.history.replaceState(null, "", "/accept-invitation#token-from-link");
    const AcceptInvitation = await freshPage();

    const first = renderWithProviders(
      <StrictMode>
        <AcceptInvitation />
      </StrictMode>,
    );
    expect(window.location.hash).toBe("");
    first.unmount();
    renderWithProviders(<AcceptInvitation />);

    expect(await screen.findByLabelText("New password")).toBeTruthy();
    expect(screen.queryByText("This invitation has ended")).toBeNull();
    expect(vi.mocked(lookAtInvitation).mock.calls.every(([token]) => token === "token-from-link")).toBe(true);
  });

  it("says the invitation has ended when the link has no token", async () => {
    window.history.replaceState(null, "", "/accept-invitation");
    const AcceptInvitation = await freshPage();

    renderWithProviders(<AcceptInvitation />);

    expect(await screen.findByText("This invitation has ended")).toBeTruthy();
    await waitFor(() => expect(lookAtInvitation).not.toHaveBeenCalled());
  });
});
