// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { decodeSite, encodeSite, type Site } from "@/lib/site";

import { apiServer, OPEN_SITE, problem, SUNRISE, SUNRISE_TENANT } from "./api-server";

let siteAt: (host: string) => Promise<Site>;
let logged: string[];

beforeEach(async () => {
  vi.resetModules(); // each test starts with an empty cache
  ({ siteAt } = await import("@/lib/site"));
  logged = [];
  vi.spyOn(console, "error").mockImplementation((line: string) => void logged.push(line));
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
});

describe("the hospital of a host", () => {
  it("asks the API with exactly the visitor's Host", async () => {
    const seen = await apiServer(() => ({ body: SUNRISE }));
    expect(await siteAt("book.sunrise.example:3400")).toEqual(OPEN_SITE);
    expect(seen).toHaveLength(1);
    expect(seen[0].url).toBe("/api/patient/v1/tenant");
    expect(seen[0].headers.host).toBe("book.sunrise.example:3400");
    expect(seen[0].headers["x-forwarded-host"]).toBeUndefined();
  });

  it("never gives one hospital's host another hospital's page", async () => {
    await apiServer(({ headers }) => ({ body: { ...SUNRISE, name: `Hospital of ${headers.host}` } }));
    const both = await Promise.all([siteAt("a.example"), siteAt("b.example")]);
    expect(both.map((site) => site.state === "open" && site.tenant.name)).toEqual(["Hospital of a.example", "Hospital of b.example"]);
  });

  it("asks once for visitors who come together, and again after 60 seconds", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const seen = await apiServer(() => ({ body: SUNRISE }));
    await Promise.all([siteAt("a.example"), siteAt("a.example"), siteAt("a.example")]);
    expect(seen).toHaveLength(1);
    vi.advanceTimersByTime(59_999);
    await siteAt("a.example");
    expect(seen).toHaveLength(1);
    vi.advanceTimersByTime(1);
    await siteAt("a.example");
    expect(seen).toHaveLength(2);
  });

  // 500 real calls: more than the default 5 s on a busy machine.
  it("remembers a limited number of hosts, whatever a caller sends as Host", { timeout: 60_000 }, async () => {
    const seen = await apiServer(() => problem(404, "NOT_FOUND"));
    for (let batch = 0; batch < 10; batch += 1) {
      await Promise.all(Array.from({ length: 50 }, (_, n) => siteAt(`h${batch * 50 + n}.example`)));
    }
    await siteAt("one-more.example");
    expect(seen).toHaveLength(501);
    await siteAt("h499.example");
    expect(seen).toHaveLength(501);
    await siteAt("h0.example");
    expect(seen).toHaveLength(502);
  });
});

describe("no page to show", () => {
  it("treats the API's 404 as an address without a hospital, and logs nothing: anyone can cause it", async () => {
    await apiServer(() => problem(404, "NOT_FOUND"));
    expect(await siteAt("who.example")).toEqual({ state: "unknown" });
    expect(logged).toEqual([]);
  });

  it("does not take another server's 404 for that answer", async () => {
    await apiServer(() => ({ status: 404, body: { error: { code: "NOT_FOUND", message: "no such route" } } }));
    expect(await siteAt("a.example")).toMatchObject({ state: "unavailable", code: "SERVICE_UNAVAILABLE" });
    expect(JSON.parse(logged[0])).toMatchObject({ code: "BAD_RESPONSE", status: 404 });
  });

  it("keeps the API's code and request id, so support can find the failure", async () => {
    await apiServer(() => problem(503, "SERVICE_UNAVAILABLE", "req-42"));
    expect(await siteAt("a.example")).toEqual({ state: "unavailable", code: "SERVICE_UNAVAILABLE", reference: "req-42" });
    expect(JSON.parse(logged[0])).toEqual({
      level: "error", event: "tenant_lookup_failed", code: "SERVICE_UNAVAILABLE", status: 503, host: "a.example", request_id: "req-42",
    });
  });

  it("sends its own request id, and shows that one when the API does not answer", async () => {
    vi.stubEnv("API_PORT", "1");
    const site = await siteAt("a.example");
    // Not NETWORK_ERROR: its text is about something the patient tried to save (LLD 12.13).
    expect(site).toMatchObject({ state: "unavailable", code: "SERVICE_UNAVAILABLE" });
    const line = JSON.parse(logged[0]);
    expect(line).toMatchObject({ code: "NETWORK_ERROR", status: null });
    expect(line.request_id).toBe(site.state === "unavailable" && site.reference);
    expect(line.request_id).toMatch(/^[0-9a-f-]{36}$/);
    expect(logged[0]).not.toContain("127.0.0.1");
  });

  it("gives up after 6 seconds", async () => {
    const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
      expect(ms).toBe(6_000);
      return AbortSignal.abort(new DOMException("slow", "TimeoutError"));
    });
    await apiServer(() => ({ hang: true }));
    expect(await siteAt("a.example")).toMatchObject({ state: "unavailable", code: "SERVICE_UNAVAILABLE" });
    expect(JSON.parse(logged[0])).toMatchObject({ code: "TIMEOUT", status: null });
    expect(timeout).toHaveBeenCalledOnce();
  });

  it.each([
    ["no name", { ...SUNRISE, name: " " }],
    ["a missing field", { name: "Sunrise" }],
    ["not JSON of the contract", []],
  ])("refuses an answer with %s instead of showing half a page", async (_what, body) => {
    await apiServer(() => ({ body }));
    expect(await siteAt("a.example")).toMatchObject({ state: "unavailable", code: "SERVICE_UNAVAILABLE" });
    expect(JSON.parse(logged[0])).toMatchObject({ code: "BAD_RESPONSE", status: 200 });
    expect(logged[0]).not.toContain("Sunrise");
  });

  it("asks again at the next visit after a failure", async () => {
    let up = false;
    await apiServer(() => (up ? { body: SUNRISE } : problem(503, "SERVICE_UNAVAILABLE")));
    expect((await siteAt("a.example")).state).toBe("unavailable");
    up = true;
    expect((await siteAt("a.example")).state).toBe("open");
  });
});

describe("the hand-over from proxy.ts to a page", () => {
  it("survives any script in a hospital's name, which a plain header cannot hold", () => {
    const site: Site = { state: "open", tenant: { ...SUNRISE_TENANT, name: "सनराइज़ अस्पताल 🙂" } };
    expect(encodeSite(site)).toMatch(/^[\w-]+$/);
    expect(decodeSite(encodeSite(site))).toEqual(site);
  });

  it.each([null, "", "not-a-site", Buffer.from('{"state":"open"}').toString("base64url")])("refuses %j", (value) => {
    expect(() => decodeSite(value)).toThrow();
  });
});
