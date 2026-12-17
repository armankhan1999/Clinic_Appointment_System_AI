// @vitest-environment node
import { getRewrittenUrl, unstable_doesMiddlewareMatch as proxyRunsOn } from "next/experimental/testing/server";
import { NextRequest, type NextResponse } from "next/server";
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

/** The page that Next.js renders for it. */
const renders = (response: NextResponse) => getRewrittenUrl(response)?.replace("https://book.sunrise.example", "");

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

// P8-S01-AC4, in the order of LLD 12.14. The order itself is tested in packages/i18n.
describe("the language of a request", () => {
  it("is the hospital's own when the visitor has not chosen one", async () => {
    await apiServer(() => ({ body: SUNRISE })); // its default is Hindi
    expect(renders(await visit("/?a=1&b=2", { "accept-language": "en" }))).toBe("/hi?a=1&b=2");
  });

  it("is the visitor's choice, from a path or from the cookie that remembers it", async () => {
    await apiServer(() => ({ body: SUNRISE }));
    const chosen = await visit("/en");
    expect(renders(chosen)).toBe("/en");
    const cookie = chosen.headers.get("set-cookie") ?? "";
    expect(cookie.split("; ").sort()).toEqual(["HttpOnly", "Path=/", "SameSite=lax", "Secure", "ss_lang=en"]);
    expect(renders(await visit("/", { cookie: "ss_lang=en" }))).toBe("/en");
  });

  it("is remembered only when the visitor chose it", async () => {
    await apiServer(() => ({ body: SUNRISE }));
    expect((await visit("/")).headers.get("set-cookie")).toBeNull();
  });
});

describe("the page of a request", () => {
  it.each(["/no/such/page", "/missing", "/no-hospital", "/ta", "/en/en", "//evil.example/", "/%2F%2Fevil.example", "/api/staff"])(
    "is the hospital's missing page, with status 404, at %s",
    async (path) => {
      await apiServer(() => ({ body: SUNRISE }));
      const response = await visit(path, { cookie: "ss_lang=en" });
      expect([renders(response), response.status]).toEqual(["/en/missing", 404]);
    },
  );

  it("is the same at every address of a host without a hospital, in the browser's language", async () => {
    await apiServer(({ headers }) => (headers.host === "down.example" ? problem(503, "INTERNAL") : problem(404, "NOT_FOUND")));
    for (const [host, status] of [["nobody.example", 404], ["down.example", 503]] as const) {
      for (const path of ["/", "/no/such/page"]) {
        const response = await visit(path, { host, "accept-language": "hi-IN,hi;q=0.9,en;q=0.8" });
        expect([renders(response), response.status]).toEqual(["/hi/no-hospital", status]);
      }
    }
  });
});

// P8-S01-AC2
describe("content security policy", () => {
  const policyOf = (response: Response) => response.headers.get("content-security-policy") ?? "";
  const nonceOf = (response: Response) => /'nonce-([^']+)'/.exec(policyOf(response))?.[1] ?? "";

  it("allows our own origin, and only scripts and styles with this request's nonce", async () => {
    await apiServer(() => ({ body: SUNRISE }));
    const response = await visit("/");
    const nonce = nonceOf(response);
    expect(Buffer.from(nonce, "base64")).toHaveLength(16);
    expect(policyOf(response).split("; ")).toEqual([
      "default-src 'self'",
      `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'`,
      `style-src 'self' 'nonce-${nonce}'`,
      "img-src 'self' blob: data:",
      "font-src 'self'",
      "connect-src 'self'",
      "object-src 'none'",
      "base-uri 'self'",
      "form-action 'self'",
      "frame-ancestors 'none'",
      "report-uri /api/patient/v1/csp-reports",
      "report-to csp",
    ]);
    expect(response.headers.get("reporting-endpoints")).toBe('csp="/api/patient/v1/csp-reports"');
  });

  it("has a new nonce for every request", async () => {
    await apiServer(() => ({ body: SUNRISE }));
    const nonces = await Promise.all(Array.from({ length: 50 }, async () => nonceOf(await visit("/"))));
    expect(new Set(nonces).size).toBe(50);
  });

  it("is handed to the renderer, replacing one the visitor sent", async () => {
    await apiServer(() => ({ body: SUNRISE }));
    const response = await visit("/", { "content-security-policy": "script-src 'nonce-attacker'" });
    expect(response.headers.get("x-middleware-request-content-security-policy")).toBe(policyOf(response));
    expect(policyOf(response)).not.toContain("attacker");
  });

  it("is also on the pages for a host without a hospital and for an API that is down", async () => {
    await apiServer(({ headers }) => (headers.host === "down.example" ? problem(503, "INTERNAL") : problem(404, "NOT_FOUND")));
    for (const host of ["nobody.example", "down.example"]) expect(nonceOf(await visit("/", { host }))).not.toBe("");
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
