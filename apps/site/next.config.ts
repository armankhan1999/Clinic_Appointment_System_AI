import { contentSecurityPolicy, securityHeaders } from "@slotsense/config/security-headers";
import type { NextConfig } from "next";

import { siteEnv } from "./lib/env";

// Fail the build, not the visitor, when the public links are misconfigured.
siteEnv();

const isDev = process.env.NODE_ENV === "development";

/*
 * Static CSP set via headers() ("without nonces" in the Next.js CSP guide), because the site is prerendered.
 * The site loads nothing from third parties: fonts are self-hosted by next/font and there is no analytics.
 */
const policy = contentSecurityPolicy({ development: isDev, upgradeInsecureRequests: !isDev });

const nextConfig: NextConfig = {
  poweredByHeader: false,
  async headers() {
    return [{ source: "/:path*", headers: securityHeaders({ referrerPolicy: "strict-origin-when-cross-origin", contentSecurityPolicy: policy }) }];
  },
};

export default nextConfig;
