import path from "node:path";

import { localApiRewrite } from "@slotsense/config/local-api";
import { securityHeaders } from "@slotsense/config/security-headers";
import type { NextConfig } from "next";

const API_PREFIX = "/api/ops/v1";
const repositoryRoot = path.join(__dirname, "../..");

// In the cloud the edge routes /api/* before it reaches Next.js (FE-01), so production has no rewrite
// unless API_PORT asks for one, as the local demo stack does.
const apiPort = process.env.API_PORT ?? (process.env.NODE_ENV === "development" ? "8000" : undefined);

const nextConfig: NextConfig = {
  output: "standalone",
  // The workspace packages and node_modules live above this folder.
  outputFileTracingRoot: repositoryRoot,
  turbopack: { root: repositoryRoot },
  poweredByHeader: false,
  async rewrites() {
    return apiPort === undefined ? [] : [localApiRewrite(API_PREFIX, apiPort)];
  },
  async headers() {
    return [
      {
        // API responses keep the API's own headers. proxy.ts adds the Content-Security-Policy with a fresh nonce.
        source: "/((?!api/).*)",
        headers: [
          ...securityHeaders({ referrerPolicy: "no-referrer" }),
          { key: "X-Robots-Tag", value: "noindex, nofollow" },
        ],
      },
    ];
  },
};

export default nextConfig;
