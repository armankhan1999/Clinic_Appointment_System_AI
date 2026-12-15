import { localApiRewrite } from "@slotsense/config/local-api";
import { contentSecurityPolicy, securityHeaders } from "@slotsense/config/security-headers";
import type { NextConfig } from "next";

/*
 * Static CSP set via headers() ("without nonces" in the Next.js CSP guide), because the dashboard's pages are
 * prerendered. The policy itself is built in packages/config, the same way for every app.
 */
const policy = contentSecurityPolicy({ development: process.env.NODE_ENV === "development", blobImages: true });

const nextConfig: NextConfig = {
  cacheComponents: true,
  partialPrefetching: true,
  poweredByHeader: false,
  async rewrites() {
    // The original dev PC uses API_PORT=8010 because another program holds 8000 (D-27).
    return [localApiRewrite("/api/v1", process.env.API_PORT ?? "8000")];
  },
  async headers() {
    return [
      {
        // API responses keep the API's own security headers.
        source: "/((?!api/).*)",
        headers: securityHeaders({ referrerPolicy: "no-referrer", contentSecurityPolicy: policy }),
      },
    ];
  },
};

export default nextConfig;
