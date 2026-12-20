// @vitest-environment node
import { describe, expect, it } from "vitest";

import config from "@/next.config";

describe("next.config", () => {
  it("builds the standalone server the container image runs", () => {
    expect(config.output).toBe("standalone");
    expect(config.poweredByHeader).toBe(false);
  });

  it("has no rewrite: one would replace the Host the API finds the hospital by", () => {
    expect(config.rewrites).toBeUndefined();
  });

  it("sends no referrer from any page, because links carry one-time tokens", async () => {
    const [{ source, headers }] = (await config.headers?.()) ?? [];
    const byName = new Map(headers.map(({ key, value }) => [key, value]));
    expect(source).toBe("/((?!api/).*)");
    expect(byName.get("Referrer-Policy")).toBe("no-referrer");
    expect(byName.get("X-Frame-Options")).toBe("DENY");
    expect(byName.get("X-Content-Type-Options")).toBe("nosniff");
    expect(byName.get("Permissions-Policy")).toContain("camera=()");
  });
});
