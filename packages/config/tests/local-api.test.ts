import { describe, expect, it } from "vitest";

import { localApiOrigin, localApiRewrite } from "@slotsense/config/local-api";

describe("localApiRewrite", () => {
  it("forwards one API prefix to FastAPI on this machine", () => {
    expect(localApiRewrite("/api/ops/v1", "8010")).toEqual({
      source: "/api/ops/v1/:path*",
      destination: "http://127.0.0.1:8010/api/ops/v1/:path*",
    });
  });

  it.each(["", "0", "65536", "80a", "-1", "8000.5", "evil.example:80"])("refuses %j, so the host never changes", (port) => {
    expect(() => localApiRewrite("/api/v1", port)).toThrow(/API_PORT must be a TCP port number/);
    expect(() => localApiOrigin(port)).toThrow(/API_PORT must be a TCP port number/);
  });
});
