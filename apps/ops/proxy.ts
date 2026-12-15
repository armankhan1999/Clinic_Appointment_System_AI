import { randomBytes } from "node:crypto";

import { loginUrlFor } from "@slotsense/api-client/navigation";
import { contentSecurityPolicy } from "@slotsense/config/security-headers";
import { NextResponse, type NextRequest } from "next/server";

import { SESSION_COOKIE } from "@/lib/session-cookie";

const CSP_HEADER = "Content-Security-Policy";

/**
 * Runs before every page. Without a session cookie the only page there is, is the sign-in page. Whether a
 * cookie is valid and what the operator may do is decided by the operations API on every request.
 */
export function proxy(request: NextRequest) {
  const policy = contentSecurityPolicy({
    development: process.env.NODE_ENV === "development",
    nonce: randomBytes(16).toString("base64"),
  });

  const { pathname, search } = request.nextUrl;
  if (pathname !== "/login" && !request.cookies.get(SESSION_COOKIE)?.value) {
    const redirect = NextResponse.redirect(new URL(loginUrlFor(`${pathname}${search}`), request.url));
    redirect.headers.set(CSP_HEADER, policy);
    return redirect;
  }

  // Next.js reads the nonce from the request's policy and puts it on every script and style it renders.
  const headers = new Headers(request.headers);
  headers.set(CSP_HEADER, policy);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set(CSP_HEADER, policy);
  return response;
}

export const config = {
  // Everything except the API rewrite, Next's static files and the icon. Prefetches are included on purpose.
  matcher: ["/((?!api/|_next/static/|_next/image|favicon\\.ico$).*)"],
};
