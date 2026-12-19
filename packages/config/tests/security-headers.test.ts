import { describe, expect, it } from "vitest";

import { contentSecurityPolicy, reportingEndpoints, securityHeaders } from "@slotsense/config/security-headers";

function directives(policy: string): Map<string, string> {
  return new Map(
    policy.split("; ").map((part) => {
      const [name, ...values] = part.split(" ");
      return [name, values.join(" ")];
    }),
  );
}

describe("contentSecurityPolicy without a nonce (prerendered apps)", () => {
  // The exact strings apps/web and apps/site sent before the builder existed: the move changes no policy.
  it("gives apps/web the policy it had before", () => {
    expect(contentSecurityPolicy({ development: false, blobImages: true })).toBe(
      "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
    );
  });

  it("gives apps/site the policy it had before", () => {
    expect(contentSecurityPolicy({ development: false, upgradeInsecureRequests: true })).toBe(
      "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; upgrade-insecure-requests",
    );
  });

  it("allows eval in development only, where React needs it for error overlays", () => {
    expect(directives(contentSecurityPolicy({ development: true })).get("script-src")).toBe(
      "'self' 'unsafe-inline' 'unsafe-eval'",
    );
  });
});

describe("contentSecurityPolicy with a nonce (apps/ops)", () => {
  it("runs only scripts and styles that carry the nonce, and nothing inline without it", () => {
    const policy = contentSecurityPolicy({ nonce: "abc123==", development: false });
    const parsed = directives(policy);

    expect(parsed.get("script-src")).toBe("'self' 'nonce-abc123==' 'strict-dynamic'");
    expect(parsed.get("style-src")).toBe("'self' 'nonce-abc123=='");
    expect(policy).not.toContain("unsafe-inline");
    expect(policy).not.toContain("unsafe-eval");
  });

  it("keeps every other directive as strict as the apps/web policy", () => {
    const strict = directives(contentSecurityPolicy({ nonce: "abc", development: false }));
    const web = directives(contentSecurityPolicy({ development: false }));

    for (const name of ["default-src", "connect-src", "font-src", "object-src", "base-uri", "form-action", "frame-ancestors"]) {
      expect(strict.get(name)).toBe(web.get(name));
    }
    expect(strict.get("frame-ancestors")).toBe("'none'");
    expect(strict.get("object-src")).toBe("'none'");
  });

  it("allows inline styles in development, where the Next.js error overlay injects them", () => {
    const parsed = directives(contentSecurityPolicy({ nonce: "abc", development: true }));
    expect(parsed.get("style-src")).toBe("'self' 'unsafe-inline'");
    expect(parsed.get("script-src")).toBe("'self' 'nonce-abc' 'strict-dynamic' 'unsafe-eval'");
  });
});

// P8-S01-AC2: browsers tell us about a violation.
describe("violation reports", () => {
  it("go to one path on the page's own origin, in the old and the new way", () => {
    const parsed = directives(contentSecurityPolicy({ nonce: "abc", development: false, reportPath: "/api/patient/v1/csp-reports" }));
    expect(parsed.get("report-uri")).toBe("/api/patient/v1/csp-reports");
    expect(reportingEndpoints("/api/patient/v1/csp-reports")).toBe(`${parsed.get("report-to")}="/api/patient/v1/csp-reports"`);
  });

  it("are not asked for by an app without an endpoint", () => {
    expect(contentSecurityPolicy({ nonce: "abc", development: false })).not.toContain("report-");
  });
});

describe("securityHeaders", () => {
  const asMap = (headers: { key: string; value: string }[]) => new Map(headers.map(({ key, value }) => [key, value]));

  it("sends the same fixed headers for every app", () => {
    const headers = asMap(securityHeaders({ referrerPolicy: "no-referrer" }));
    expect(headers.get("X-Content-Type-Options")).toBe("nosniff");
    expect(headers.get("X-Frame-Options")).toBe("DENY");
    expect(headers.get("Cross-Origin-Opener-Policy")).toBe("same-origin");
    expect(headers.get("Referrer-Policy")).toBe("no-referrer");
    expect(headers.get("Permissions-Policy")).toBe(
      "camera=(), microphone=(), geolocation=(), payment=(), usb=(), browsing-topics=()",
    );
  });

  it("includes a static policy when given one, and leaves it out when proxy.ts sends it per request", () => {
    const policy = contentSecurityPolicy({ development: false });
    expect(asMap(securityHeaders({ referrerPolicy: "no-referrer", contentSecurityPolicy: policy })).get("Content-Security-Policy")).toBe(policy);
    expect(asMap(securityHeaders({ referrerPolicy: "no-referrer" })).has("Content-Security-Policy")).toBe(false);
  });
});
