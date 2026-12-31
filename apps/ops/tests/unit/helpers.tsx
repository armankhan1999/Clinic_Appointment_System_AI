import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { vi } from "vitest";

import { Providers } from "@/components/providers";

export const jsonResponse = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

/** An operator session as the operations API answers GET /auth/me (backend LLD 7.5). */
export const operatorSession = (csrfToken = "csrf-1") => ({
  operator: { id: "0190a1b2-0000-7000-8000-000000000001", email: "asha@slotsense.test", display_name: "Asha Rao", role: "support" },
  csrf_token: csrfToken,
  expires_at: "2027-01-01T08:00:00Z",
  mfa_at: "2027-01-01T00:00:00Z",
  idle_timeout_seconds: 900,
  active_grants: [],
});

export const unauthenticated = () =>
  jsonResponse(401, { error: { code: "UNAUTHENTICATED", message: "The session has ended." } });

type Call = { url: string; method: string; csrf: string | null };

/** Replaces fetch with a fixed list of answers and records what the console sent. */
export function stubFetch(answers: (Response | Promise<Response> | Error)[]): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    calls.push({ url, method: init.method ?? "GET", csrf: new Headers(init.headers).get("X-CSRF-Token") });
    const next = answers.shift();
    if (next === undefined) throw new Error(`Unexpected fetch: ${url}`);
    if (next instanceof Error) throw next;
    return next;
  });
  return calls;
}

export const renderConsole = (ui: ReactElement) => render(<Providers>{ui}</Providers>);
