import { randomBytes } from "node:crypto";

import { contentSecurityPolicy, reportingEndpoints } from "@slotsense/config/security-headers";
import { NextResponse, type NextRequest } from "next/server";

import { API_PREFIX } from "@/lib/patient-api";
import { encodeSite, SITE_HEADER, SITE_STATUS, siteAt } from "@/lib/site";

const CSP_HEADER = "Content-Security-Policy";
const REPORT_PATH = `${API_PREFIX}/csp-reports`;

/** Runs before every page: finds the hospital of the request's host and hands it to the page. */
export async function proxy(request: NextRequest) {
  const site = await siteAt(request.headers.get("host") ?? "");
  const policy = contentSecurityPolicy({
    development: process.env.NODE_ENV === "development",
    nonce: randomBytes(16).toString("base64"),
    blobImages: true,
    reportPath: REPORT_PATH,
  });

  const headers = new Headers(request.headers);
  headers.set(SITE_HEADER, encodeSite(site));
  // Next.js reads the nonce from the request's policy and puts it on every script and style it renders.
  headers.set(CSP_HEADER, policy);
  const response = NextResponse.next({ request: { headers }, status: SITE_STATUS[site.state] });
  response.headers.set(CSP_HEADER, policy);
  response.headers.set("Reporting-Endpoints", reportingEndpoints(REPORT_PATH));
  return response;
}

export const config = {
  // Everything except the patient API, Next's static files and the icon. Any other /api path is an unknown page.
  matcher: ["/((?!api/patient/v1/|_next/static/|_next/image|favicon\\.ico$).*)"],
};
