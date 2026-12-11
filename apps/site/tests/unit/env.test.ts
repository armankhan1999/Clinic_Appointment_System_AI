import { describe, expect, it } from "vitest";

import { parseSiteEnv } from "@/lib/env";

const valid = { NEXT_PUBLIC_APP_URL: "https://app.example.com", NEXT_PUBLIC_CONTACT_EMAIL: "sales@example.com" };

describe("parseSiteEnv", () => {
  it("accepts an http(s) app URL and an email, and drops trailing slashes", () => {
    expect(parseSiteEnv({ ...valid, NEXT_PUBLIC_APP_URL: "https://app.example.com//" })).toEqual({
      appUrl: "https://app.example.com",
      contactEmail: "sales@example.com",
    });
    expect(parseSiteEnv({ ...valid, NEXT_PUBLIC_APP_URL: "http://localhost:3100" }).appUrl).toBe(
      "http://localhost:3100",
    );
  });

  it("rejects missing values with the variable name in the message", () => {
    expect(() => parseSiteEnv({})).toThrow(/NEXT_PUBLIC_APP_URL.*NEXT_PUBLIC_CONTACT_EMAIL/);
  });

  it("rejects non-http links such as javascript: URLs", () => {
    expect(() => parseSiteEnv({ ...valid, NEXT_PUBLIC_APP_URL: "javascript:alert(1)" })).toThrow(/http\(s\) URL/);
    expect(() => parseSiteEnv({ ...valid, NEXT_PUBLIC_APP_URL: "ftp://example.com" })).toThrow(/http\(s\) URL/);
  });

  it("rejects an invalid contact email", () => {
    expect(() => parseSiteEnv({ ...valid, NEXT_PUBLIC_CONTACT_EMAIL: "sales at example" })).toThrow(/email/);
  });
});
