import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";

import { createApiClient, errorFromResponse } from "@slotsense/api-client/client";
import { ApiError } from "@slotsense/api-client/errors";

const sessionSchema = z.object({ user: z.object({ id: z.string() }), csrf_token: z.string().min(1) });
const okSchema = z.object({ ok: z.boolean() });

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const staleCsrf = () => json(403, { error: { code: "FORBIDDEN", message: "stale", details: { reason: "csrf" } } });
const session = (id: string, csrf: string) => json(200, { user: { id }, csrf_token: csrf });

type Call = { url: string; method: string; csrf: string | null };

function stubFetch(responses: Response[]): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", async (input: string, init: RequestInit) => {
    calls.push({ url: input, method: init.method ?? "GET", csrf: new Headers(init.headers).get("X-CSRF-Token") });
    const next = responses.shift();
    if (!next) throw new Error(`Unexpected fetch: ${input}`);
    return next;
  });
  return calls;
}

const staff = () => createApiClient({ basePath: "/api/v1", sessionSchema, identityOf: (s) => s.user.id });
const operator = () => createApiClient({ basePath: "/api/ops/v1", sessionSchema, identityOf: (s) => s.csrf_token });

beforeEach(() => vi.useRealTimers());
afterEach(() => vi.unstubAllGlobals());

describe("createApiClient", () => {
  it("keeps every call under its own API prefix", async () => {
    const calls = stubFetch([json(200, { ok: true }), session("o-1", "csrf-o")]);
    const client = operator();

    await client.apiRequest("/tenants", okSchema, { query: { page: 2 } });
    await client.fetchSession();

    expect(calls.map((call) => call.url)).toEqual(["/api/ops/v1/tenants?page=2", "/api/ops/v1/auth/me"]);
  });

  it("never shares a CSRF token or a 401 handler between two clients", async () => {
    stubFetch([session("u-1", "csrf-staff"), json(401, { error: { code: "UNAUTHENTICATED", message: "ended" } })]);
    const [first, second] = [staff(), operator()];
    const firstSignedOut = vi.fn();
    const secondSignedOut = vi.fn();
    first.setUnauthenticatedHandler(firstSignedOut);
    second.setUnauthenticatedHandler(secondSignedOut);

    await first.fetchSession();
    expect(first.getCsrfToken()).toBe("csrf-staff");
    expect(second.getCsrfToken()).toBeNull();

    await expect(second.fetchSession()).rejects.toMatchObject({ status: 401 });
    expect(secondSignedOut).toHaveBeenCalledTimes(1);
    expect(firstSignedOut).not.toHaveBeenCalled();
    expect(first.getCsrfToken()).toBe("csrf-staff");
  });

  it("refuses a session answer that breaks the app's own schema", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    stubFetch([json(200, { user: { id: "o-1" } })]);
    const client = operator();

    await expect(client.fetchSession()).rejects.toMatchObject({ code: "BAD_RESPONSE" });
    expect(client.getCsrfToken()).toBeNull();
  });
});

describe("errorFromResponse", () => {
  it("reads problem details, the format the patient API answers with", () => {
    const error = errorFromResponse(
      503,
      { type: "about:blank", title: "Service unavailable", status: 503, code: "SERVICE_UNAVAILABLE", detail: "Something went wrong. Please try again.", request_id: "req-9", retryable: true },
      "hdr-9",
    );
    expect(error).toMatchObject({ status: 503, code: "SERVICE_UNAVAILABLE", requestId: "req-9", message: "Something went wrong. Please try again." });
  });

  it("takes the request id from the header and the message from the code when the problem has neither", () => {
    const error = errorFromResponse(404, { title: "Not found", status: 404, code: "NOT_FOUND" }, "hdr-1");
    expect(error).toMatchObject({ code: "NOT_FOUND", requestId: "hdr-1", message: "We couldn't find that. It may have been removed." });
  });

  it("still reads the Phase 1 envelope", () => {
    const error = errorFromResponse(409, { error: { code: "SLOT_TAKEN", message: "Taken", request_id: "req-2" } }, null);
    expect(error).toMatchObject({ code: "SLOT_TAKEN", requestId: "req-2", message: "Taken" });
  });
});

describe("retry after a stale CSRF token", () => {
  it("repeats the write once when the session still belongs to the same person", async () => {
    const calls = stubFetch([staleCsrf(), session("u-1", "csrf-2"), json(200, { ok: true })]);
    const client = staff();
    client.setCsrfToken("csrf-1");
    client.setSessionUserSource(() => "u-1");

    await expect(client.apiRequest("/doctors", okSchema, { method: "POST", body: {} })).resolves.toEqual({ ok: true });
    expect(calls.map((call) => `${call.method} ${call.csrf}`)).toEqual(["POST csrf-1", "GET null", "POST csrf-2"]);
  });

  it("stops and reports a changed session when the app's identity rule says it is someone else", async () => {
    const calls = stubFetch([staleCsrf(), session("o-1", "csrf-2")]);
    const changed = vi.fn();
    const client = operator();
    client.setCsrfToken("csrf-1");
    client.setSessionUserSource(() => "csrf-1");
    client.setSessionChangedHandler(changed);

    const error = await client.apiRequest("/tenants", okSchema, { method: "POST", body: {} }).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).code).toBe("SESSION_CHANGED");
    expect(changed).toHaveBeenCalledTimes(1);
    expect(calls).toHaveLength(2);
    expect(client.getCsrfToken()).toBeNull();
  });
});
