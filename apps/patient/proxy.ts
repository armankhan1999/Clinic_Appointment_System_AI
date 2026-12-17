import { NextResponse, type NextRequest } from "next/server";

import { encodeSite, SITE_HEADER, SITE_STATUS, siteAt } from "@/lib/site";

/** Runs before every page: finds the hospital of the request's host and hands it to the page. */
export async function proxy(request: NextRequest) {
  const site = await siteAt(request.headers.get("host") ?? "");

  const headers = new Headers(request.headers);
  headers.set(SITE_HEADER, encodeSite(site));
  return NextResponse.next({ request: { headers }, status: SITE_STATUS[site.state] });
}

export const config = {
  // Everything except the patient API, Next's static files and the icon. Any other /api path is an unknown page.
  matcher: ["/((?!api/patient/v1/|_next/static/|_next/image|favicon\\.ico$).*)"],
};
