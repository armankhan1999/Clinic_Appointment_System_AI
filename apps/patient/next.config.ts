import path from "node:path";

import { securityHeaders } from "@slotsense/config/security-headers";
import type { NextConfig } from "next";

const repositoryRoot = path.join(__dirname, "../..");

const nextConfig: NextConfig = {
  output: "standalone",
  // The workspace packages and node_modules live above this folder.
  outputFileTracingRoot: repositoryRoot,
  turbopack: { root: repositoryRoot },
  poweredByHeader: false,
  async headers() {
    return [
      {
        // API responses keep the API's own headers. No referrer anywhere: links carry one-time tokens in their path.
        source: "/((?!api/).*)",
        headers: securityHeaders({ referrerPolicy: "no-referrer" }),
      },
    ];
  },
};

export default nextConfig;
