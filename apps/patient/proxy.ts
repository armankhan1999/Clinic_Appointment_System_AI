import { randomBytes } from "node:crypto";

import { chooseLocale, localePath, splitLocale } from "@slotsense/i18n/locales";
import { contentSecurityPolicy, reportingEndpoints } from "@slotsense/config/security-headers";
import { NextResponse, type NextRequest } from "next/server";

import { MISSING_PAGE, NO_HOSPITAL_PAGE, PAGES } from "@/lib/pages";
import { API_PREFIX } from "@/lib/patient-api";
import { encodeSite, SITE_HEADER, SITE_STATUS, siteAt } from "@/lib/site";

/** The language the visitor chose. It ends with the browser session and says nothing about the person. */
const LANGUAGE_COOKIE = "ss_lang";
const CSP_HEADER = "Content-Security-Policy";
const REPORT_PATH = `${API_PREFIX}/csp-reports`;

/** Runs before every page: finds the hospital of the request's host and the visitor's language, and picks the page. */
export async function proxy(request: NextRequest) {
  const site = await siteAt(request.headers.get("host") ?? "");
  const { locale: asked, path } = splitLocale(request.nextUrl.pathname);
  const locale = chooseLocale({
    path: asked,
    cookie: request.cookies.get(LANGUAGE_COOKIE)?.value,
    tenantDefault: site.state === "open" ? site.tenant.default_locale : undefined,
    acceptLanguage: request.headers.get("accept-language"),
  });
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
  const found = PAGES.has(path);
  const page = site.state !== "open" ? NO_HOSPITAL_PAGE : found ? path : MISSING_PAGE;
  const status = site.state === "open" && !found ? 404 : SITE_STATUS[site.state];
  // Always a rewrite, also to the same address: the visitor keeps the address they asked for.
  const target = new URL(`${localePath(locale, page)}${request.nextUrl.search}`, request.url);
  const response = NextResponse.rewrite(target, { request: { headers }, status });
  if (asked !== null) {
    const secure = request.nextUrl.protocol === "https:";
    response.cookies.set(LANGUAGE_COOKIE, asked, { httpOnly: true, sameSite: "lax", secure, path: "/" });
  }
  response.headers.set(CSP_HEADER, policy);
  response.headers.set("Reporting-Endpoints", reportingEndpoints(REPORT_PATH));
  return response;
}

export const config = {
  // Everything except the patient API, Next's static files and the icon. Any other /api path is an unknown page.
  matcher: ["/((?!api/patient/v1/|_next/static/|_next/image|favicon\\.ico$).*)"],
};
