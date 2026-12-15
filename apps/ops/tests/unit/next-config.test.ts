// @vitest-environment node
import { describe, expect, it, vi } from "vitest";

async function loadConfig(env: Record<string, string | undefined>) {
  vi.resetModules();
  for (const [name, value] of Object.entries(env)) vi.stubEnv(name, value);
  return (await import("@/next.config")).default;
}

describe("next.config", () => {
  it("builds the standalone server the container image runs", async () => {
    const config = await loadConfig({ NODE_ENV: "production", API_PORT: undefined });
    expect(config.output).toBe("standalone");
    expect(config.poweredByHeader).toBe(false);
  });

  it("has no API rewrite in production, where the edge routes /api/* (FE-01)", async () => {
    const config = await loadConfig({ NODE_ENV: "production", API_PORT: undefined });
    expect(await config.rewrites?.()).toEqual([]);
  });

  it("rewrites only the operations API to this machine in development", async () => {
    const config = await loadConfig({ NODE_ENV: "development", API_PORT: undefined });
    expect(await config.rewrites?.()).toEqual([
      { source: "/api/ops/v1/:path*", destination: "http://127.0.0.1:8000/api/ops/v1/:path*" },
    ]);
  });

  it("refuses an API_PORT that is set but is not a port", async () => {
    const config = await loadConfig({ NODE_ENV: "production", API_PORT: "" });
    await expect(config.rewrites?.()).rejects.toThrow(/API_PORT/);
  });

  it("keeps the console out of search engines and other sites' frames, and leaves the policy to proxy.ts", async () => {
    const config = await loadConfig({ NODE_ENV: "production", API_PORT: undefined });
    const [{ headers }] = (await config.headers?.()) ?? [];
    const byName = new Map(headers.map(({ key, value }) => [key, value]));
    expect(byName.get("X-Robots-Tag")).toBe("noindex, nofollow");
    expect(byName.get("X-Frame-Options")).toBe("DENY");
    expect(byName.get("Referrer-Policy")).toBe("no-referrer");
    expect(byName.has("Content-Security-Policy")).toBe(false);
  });
});
