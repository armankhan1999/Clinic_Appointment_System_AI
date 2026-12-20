// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";

import { GET, POST } from "@/app/api/patient/v1/[...path]/route";
import { register } from "@/instrumentation";
import { apiTarget } from "@/lib/patient-api";

import { apiServer, problem, SUNRISE } from "./api-server";

afterEach(() => vi.unstubAllEnvs());

function setEnv(env: Record<"NODE_ENV" | "API_PORT" | "API_ORIGIN", string | undefined>) {
  for (const [name, value] of Object.entries(env)) vi.stubEnv(name, value);
}

describe("where the API is", () => {
  it("is checked when the server starts", async () => {
    vi.stubEnv("NEXT_RUNTIME", "nodejs");
    setEnv({ NODE_ENV: "production", API_PORT: undefined, API_ORIGIN: undefined });
    await expect(register()).rejects.toThrow(/API_ORIGIN/);
    vi.stubEnv("API_PORT", "8010");
    await expect(register()).resolves.toBeUndefined();
  });

  it.each(["127.0.0.1", "::1", "[::1]"])("does not let the server start on %s, where every rewrite would fail", async (address) => {
    vi.stubEnv("NEXT_RUNTIME", "nodejs");
    vi.stubEnv("HOSTNAME", address);
    setEnv({ NODE_ENV: "production", API_PORT: "8010", API_ORIGIN: undefined });
    await expect(register()).rejects.toThrow(/HOSTNAME/);
    for (const name of ["localhost", "0.0.0.0"]) {
      vi.stubEnv("HOSTNAME", name);
      await expect(register()).resolves.toBeUndefined();
    }
  });

  it("uses the API of this machine in development", () => {
    setEnv({ NODE_ENV: "development", API_PORT: undefined, API_ORIGIN: undefined });
    expect(apiTarget()).toEqual({ origin: new URL("http://127.0.0.1:8000"), local: true });
  });

  it("uses the API inside the network in production, and forwards nothing for the browser", () => {
    setEnv({ NODE_ENV: "production", API_PORT: undefined, API_ORIGIN: "http://api.internal:8000" });
    expect(apiTarget()).toEqual({ origin: new URL("http://api.internal:8000"), local: false });
  });

  it("uses API_PORT first, which is how the local demo runs a production build", () => {
    setEnv({ NODE_ENV: "production", API_PORT: "8010", API_ORIGIN: "http://api.internal:8000" });
    expect(apiTarget()).toEqual({ origin: new URL("http://127.0.0.1:8010"), local: true });
  });

  it("refuses to guess in production", () => {
    setEnv({ NODE_ENV: "production", API_PORT: undefined, API_ORIGIN: undefined });
    expect(() => apiTarget()).toThrow(/API_ORIGIN/);
  });

  it.each(["", "api.internal", "ftp://api", "https://api.internal", "http://api/v1", "http://u:p@api", "http://api?x=1"])(
    "refuses API_ORIGIN %j",
    (origin) => {
      setEnv({ NODE_ENV: "production", API_PORT: undefined, API_ORIGIN: origin });
      expect(() => apiTarget()).toThrow(/API_ORIGIN must be an origin/);
    },
  );

  it.each(["", "80a", "70000"])("refuses API_PORT %j", (port) => {
    setEnv({ NODE_ENV: "production", API_PORT: port, API_ORIGIN: undefined });
    expect(() => apiTarget()).toThrow(/API_PORT/);
  });
});

// P8-S01-AC1: the browser's /api calls stay on the page's own origin and reach the patient API.
describe("the local way to the API", () => {
  it("passes a call on with the visitor's own Host, which is all the API finds the hospital by", async () => {
    const seen = await apiServer(() => ({ body: SUNRISE, headers: { "X-Request-ID": "r-1", "Set-Cookie": ["a=1", "b=2"] } }));
    const response = await GET(
      new Request("http://demo.localhost:3400/api/patient/v1/tenant?x=%2Fy", { headers: { host: "demo.localhost:3400", cookie: "ss_lang=hi" } }),
    );

    expect(seen).toHaveLength(1);
    expect(seen[0]).toMatchObject({ method: "GET", url: "/api/patient/v1/tenant?x=%2Fy", body: "" });
    expect(seen[0].headers).toMatchObject({ host: "demo.localhost:3400", cookie: "ss_lang=hi" });
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(SUNRISE);
    expect(response.headers.get("x-request-id")).toBe("r-1");
    expect(response.headers.getSetCookie()).toEqual(["a=1", "b=2"]);
  });

  it("drops the addresses a browser claims, so it cannot pose as many and slip past per-address limits", async () => {
    const seen = await apiServer(() => ({ body: SUNRISE }));
    const claims = {
      forwarded: "for=203.0.113.9",
      "x-forwarded-for": "203.0.113.9",
      "x-forwarded-host": "other.example",
      "x-forwarded-proto": "https",
      "x-real-ip": "203.0.113.9",
    };
    await GET(new Request("http://demo.localhost:3400/api/patient/v1/tenant", { headers: { host: "demo.localhost:3400", ...claims } }));

    expect(seen[0].headers).toMatchObject({ host: "demo.localhost:3400" });
    for (const name of Object.keys(claims)) expect(seen[0].headers).not.toHaveProperty(name);
  });

  it("passes a body and its type on unchanged, and an empty answer back", async () => {
    const seen = await apiServer(() => ({ status: 204 }));
    const body = JSON.stringify({ "csp-report": { "document-uri": "http://demo.localhost/", "violated-directive": "img-src" } });
    const response = await POST(
      new Request("http://demo.localhost:3400/api/patient/v1/csp-reports", {
        method: "POST",
        headers: { host: "demo.localhost:3400", "content-type": "application/csp-report" },
        body,
      }),
    );

    expect(seen[0]).toMatchObject({ method: "POST", url: "/api/patient/v1/csp-reports", body });
    expect(seen[0].headers["content-type"]).toBe("application/csp-report");
    expect([response.status, await response.text()]).toEqual([204, ""]);
  });

  it("passes the API's own error through", async () => {
    await apiServer(() => problem(404, "NOT_FOUND"));
    const response = await GET(new Request("http://x.localhost/api/patient/v1/nope", { headers: { host: "x.localhost" } }));
    expect(response.status).toBe(404);
    expect(response.headers.get("content-type")).toBe("application/problem+json");
    expect(await response.json()).toMatchObject({ code: "NOT_FOUND" });
  });

  it("says the service is unavailable when no API answers", async () => {
    vi.stubEnv("API_PORT", "1");
    const response = await GET(new Request("http://x.localhost/api/patient/v1/tenant", { headers: { host: "x.localhost" } }));
    expect(response.status).toBe(503);
    expect(await response.json()).toMatchObject({ code: "SERVICE_UNAVAILABLE" });
  });

  it("is closed in the cloud, where the edge routes /api/* (FE-01)", async () => {
    const seen = await apiServer(() => ({ body: SUNRISE }));
    setEnv({ NODE_ENV: "production", API_PORT: undefined, API_ORIGIN: `http://127.0.0.1:${process.env.API_PORT}` });
    const response = await GET(new Request("http://x.localhost/api/patient/v1/tenant", { headers: { host: "x.localhost" } }));
    expect(response.status).toBe(404);
    expect(seen).toEqual([]);
  });
});
