// @vitest-environment node
import { unstable_doesMiddlewareMatch as proxyRunsOn } from "next/experimental/testing/server";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { decodeSite, encodeSite } from "@/lib/site";
import { config } from "@/proxy";

import { apiServer, OPEN_SITE, problem, SUNRISE } from "./api-server";

let proxy: typeof import("@/proxy").proxy;

beforeEach(async () => {
  vi.resetModules(); // an empty site cache
  ({ proxy } = await import("@/proxy"));
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});
afterEach(() => vi.unstubAllEnvs());

const visit = (path: string, headers: Record<string, string> = {}) =>
  proxy(new NextRequest(`https://book.sunrise.example${path}`, { headers: { host: "book.sunrise.example", ...headers } }));

// Next.js forwards overridden request headers to the page under this prefix.
const siteOf = (response: Response) => decodeSite(response.headers.get("x-middleware-request-x-slotsense-site"));

describe("the hospital of a request", () => {
  it("is handed to the page with status 200", async () => {
    await apiServer(() => ({ body: SUNRISE }));
    const response = await visit("/");
    expect(response.status).toBe(200);
    expect(siteOf(response)).toMatchObject({ state: "open", tenant: { name: "Sunrise Hospitals" } });
  });

  it("is 404 for a host without one and 503 while the API is down", async () => {
    await apiServer(({ headers }) => (headers.host === "down.example" ? problem(503, "INTERNAL") : problem(404, "NOT_FOUND")));
    expect((await visit("/")).status).toBe(404);
    expect((await visit("/", { host: "down.example" })).status).toBe(503);
  });

  it("cannot be set by the visitor", async () => {
    await apiServer(() => problem(404, "NOT_FOUND"));
    const response = await visit("/", { "x-slotsense-site": encodeSite(OPEN_SITE), "x-forwarded-host": "dawn.example" });
    expect(siteOf(response)).toEqual({ state: "unknown" });
  });
});

describe("matcher", () => {
  const runsOn = (url: string) => proxyRunsOn({ config, nextConfig: {}, url });

  it.each(["/", "/hi", "/d/token", "/api/anything-else", "/api/patient/v2/tenant", "/logo.png", "/faviconxico"])("runs for %s", (url) => {
    expect(runsOn(url)).toBe(true);
  });

  it.each(["/api/patient/v1/tenant", "/_next/static/chunks/app.js", "/favicon.ico"])("leaves %s alone", (url) => {
    expect(runsOn(url)).toBe(false);
  });
});
