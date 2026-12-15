// @vitest-environment node
import { unstable_doesMiddlewareMatch as proxyRunsOn } from "next/experimental/testing/server";
import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";

import { config, proxy } from "@/proxy";

const ORIGIN = "https://ops.example.test";

function visit(path: string, cookie?: string) {
  return proxy(new NextRequest(`${ORIGIN}${path}`, { headers: cookie ? { cookie } : {} }));
}

const policyOf = (response: Response) => response.headers.get("Content-Security-Policy") ?? "";
const nonceOf = (response: Response) => /'nonce-([^']+)'/.exec(policyOf(response))?.[1];

// P3-S08-AC1: nothing of the console is shown without an operator session.
describe("route protection", () => {
  it.each([
    ["/", "/login"],
    ["/tenants", "/login?next=%2Ftenants"],
    ["/tenants/42?tab=keys", "/login?next=%2Ftenants%2F42%3Ftab%3Dkeys"],
    ["/loginx", "/login?next=%2Floginx"],
  ])("sends %s to the sign-in page when there is no session cookie", (path, target) => {
    const response = visit(path);
    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe(`${ORIGIN}${target}`);
  });

  it.each([
    ["an empty session cookie", "__Host-ops_session="],
    ["the hospital dashboard's cookie", "clinic_session=abc"],
    ["a cookie without the __Host- prefix, which a sibling domain could set", "ops_session=abc"],
  ])("treats %s as no session", (_name, cookie) => {
    expect(visit("/", cookie).headers.get("location")).toBe(`${ORIGIN}/login`);
  });

  it("lets a request with a session cookie through; the API decides whether it is valid", () => {
    const response = visit("/tenants", "__Host-ops_session=opaque");
    expect(response.status).toBe(200);
    expect(response.headers.get("location")).toBeNull();
  });

  it("always serves the sign-in page, so an expired cookie cannot cause a redirect loop", () => {
    expect(visit("/login").headers.get("location")).toBeNull();
    expect(visit("/login", "__Host-ops_session=expired").headers.get("location")).toBeNull();
  });
});

describe("content security policy", () => {
  it("allows only scripts and styles with this request's nonce", () => {
    const response = visit("/login");
    const nonce = nonceOf(response);
    expect(nonce).toBeTruthy();
    expect(policyOf(response)).toContain(`script-src 'self' 'nonce-${nonce}' 'strict-dynamic'`);
    expect(policyOf(response)).toContain(`style-src 'self' 'nonce-${nonce}'`);
    expect(policyOf(response)).not.toContain("unsafe-");
    expect(policyOf(response)).toContain("frame-ancestors 'none'");
  });

  it("uses a new 128-bit nonce for every request", () => {
    const nonces = Array.from({ length: 50 }, () => nonceOf(visit("/login")) ?? "");
    expect(new Set(nonces).size).toBe(50);
    for (const nonce of nonces) expect(Buffer.from(nonce, "base64")).toHaveLength(16);
  });

  it("hands the same policy to the renderer, replacing one the caller sent", () => {
    const request = new NextRequest(`${ORIGIN}/login`, {
      headers: { "Content-Security-Policy": "script-src 'nonce-attacker'" },
    });
    const response = proxy(request);
    // Next.js forwards overridden request headers to the page under this prefix.
    expect(response.headers.get("x-middleware-request-content-security-policy")).toBe(policyOf(response));
    expect(policyOf(response)).not.toContain("attacker");
  });

  it("is also on the redirect to the sign-in page", () => {
    expect(nonceOf(visit("/tenants"))).toBeTruthy();
  });
});

describe("matcher", () => {
  const runsOn = (url: string, headers?: Record<string, string>) =>
    proxyRunsOn({ config, nextConfig: {}, url, headers });

  it.each(["/", "/login", "/tenants", "/access-grants/7", "/logo.png", "/report.svg/edit"])("protects %s", (url) => {
    expect(runsOn(url)).toBe(true);
  });

  it("also runs for prefetches, so a prefetch header is no way around the check", () => {
    expect(runsOn("/tenants", { "next-router-prefetch": "1", purpose: "prefetch" })).toBe(true);
  });

  it.each(["/api/ops/v1/auth/me", "/_next/static/chunks/app.js", "/favicon.ico"])("leaves %s alone", (url) => {
    expect(runsOn(url)).toBe(false);
  });
});
