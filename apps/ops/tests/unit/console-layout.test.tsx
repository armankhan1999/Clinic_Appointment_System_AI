// @vitest-environment node
import { describe, expect, it, vi } from "vitest";

import ConsoleLayout from "@/app/(console)/layout";

const state = vi.hoisted(() => ({ cookie: undefined as string | undefined }));
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: (name: string) => (name === "__Host-ops_session" && state.cookie !== undefined ? { name, value: state.cookie } : undefined) }),
}));

// The second check behind proxy.ts: it still holds if the proxy's matcher is ever changed by mistake.
describe("console layout", () => {
  it.each([undefined, ""])("redirects to the sign-in page when the session cookie is %j", async (cookie) => {
    state.cookie = cookie;
    await expect(ConsoleLayout({ children: "secret" })).rejects.toMatchObject({ digest: expect.stringContaining("/login") });
  });

  it("hands over to the session gate when there is a cookie", async () => {
    state.cookie = "opaque";
    await expect(ConsoleLayout({ children: "page" })).resolves.toBeTruthy();
  });
});
