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

describe("idempotency keys, ETags and problem extensions", () => {
  function recordHeaders(responses: Response[]): Headers[] {
    const seen: Headers[] = [];
    vi.stubGlobal("fetch", async (_input: string, init: RequestInit) => {
      seen.push(new Headers(init.headers));
      const next = responses.shift();
      if (!next) throw new Error("Unexpected fetch");
      return next;
    });
    return seen;
  }

  it("sends an Idempotency-Key only when one is given, beside the client's own headers", async () => {
    const seen = recordHeaders([json(201, { ok: true }), json(201, { ok: true })]);
    const client = staff();
    client.setCsrfToken("csrf-1");

    await client.apiRequest("/things", okSchema, { method: "POST", body: {}, idempotencyKey: "form-key-0001" });
    await client.apiRequest("/things", okSchema, { method: "POST", body: {} });

    expect([seen[0].get("Idempotency-Key"), seen[0].get("X-CSRF-Token"), seen[0].get("Content-Type")]).toEqual([
      "form-key-0001",
      "csrf-1",
      "application/json",
    ]);
    expect(seen[1].has("Idempotency-Key")).toBe(false);
    expect(seen[1].has("If-Match")).toBe(false);
  });

  it("returns a resource's ETag as the server sent it and sends it back unchanged as If-Match", async () => {
    const tagged = (etag: string) =>
      new Response(JSON.stringify({ ok: true }), { status: 200, headers: { ETag: etag, "Content-Type": "application/json" } });
    const seen = recordHeaders([tagged('W/"7"'), json(200, { ok: true })]);
    const client = staff();
    client.setCsrfToken("csrf-1");

    const read = await client.apiRequestWithEtag("/settings", okSchema);
    const saved = await client.apiRequestWithEtag("/settings", okSchema, { method: "PATCH", body: {}, ifMatch: read.etag ?? undefined });

    expect(read).toEqual({ data: { ok: true }, etag: 'W/"7"' });
    expect(seen[1].get("If-Match")).toBe('W/"7"');
    expect(saved).toEqual({ data: { ok: true }, etag: null });
  });

  it("reads the CSRF token from the app's own session path", async () => {
    const calls = stubFetch([session("holder-1", "csrf-p"), json(201, { ok: true })]);
    const patient = createApiClient({ basePath: "/api/patient/v1", sessionSchema, identityOf: (s) => s.user.id, sessionPath: "/session" });

    await patient.apiRequest("/family", okSchema, { method: "POST", body: {} });

    expect(calls.map(({ url, csrf }) => [url, csrf])).toEqual([
      ["/api/patient/v1/session", null],
      ["/api/patient/v1/family", "csrf-p"],
    ]);
  });

  it("keeps a problem's extensions in details and its errors as field problems", () => {
    const error = errorFromResponse(
      422,
      {
        type: "urn:slotsense:problem:validation-error",
        title: "Invalid request",
        status: 422,
        detail: "Please check the details.",
        instance: "/api/v1/tenant/settings/family",
        code: "VALIDATION_ERROR",
        request_id: "req-9",
        errors: [
          { pointer: "/relationships/2/label_hi", code: "label_needs_both_languages", message: "Both languages." },
          { pointer: "/max~1members", code: "out_of_range", message: "1 to 6." },
        ],
      },
      null,
    );
    expect(error.fieldProblems).toEqual([
      { pointer: "/relationships/2/label_hi", code: "label_needs_both_languages", message: "Both languages." },
      { pointer: "/max~1members", code: "out_of_range", message: "1 to 6." },
    ]);
    expect(error.fields).toEqual(["relationships.2.label_hi", "max/members"]);
    expect(Object.keys(error.details).sort()).toEqual(["errors", "field_problems", "fields"]);

    const exists = errorFromResponse(409, { title: "Already in your family", code: "MEMBER_EXISTS", member_id: "p-1" }, null);
    expect(exists.details).toEqual({ member_id: "p-1" });
    expect(exists.fieldProblems).toEqual([]);
  });

  it("ignores field problems that are not well formed", () => {
    const error = errorFromResponse(422, { title: "Invalid", code: "VALIDATION_ERROR", errors: [{ pointer: 3 }] }, null);
    expect([error.fieldProblems, error.fields]).toEqual([[], []]);
  });
});
