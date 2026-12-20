import { callApi, apiTarget } from "@/lib/patient-api";

/*
 * The browser's way to the API on this machine, for development and the local demo. A rewrite in next.config.ts
 * cannot do it: Next.js replaces the Host header, and the API finds the hospital by it. In the cloud the edge routes
 * /api/* before Next.js (FE-01), and this route answers 404.
 */

const TIMEOUT_MS = 30_000;
// They belong to one connection, not to the message (RFC 9110, 7.6.1). The body is sent whole, with its own length.
const PER_CONNECTION = new Set([
  "connection", "content-length", "expect", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
  "transfer-encoding", "upgrade",
]);
const NO_BODY = new Set([204, 205, 304]);
// Who the client is, as the client claims it. Forwarded, they would let one browser pose as many addresses and slip
// past the API's per-address limits (the one-time-code limits among them), so the API sees this server instead.
const CLIENT_CLAIMS = new Set(["forwarded", "x-forwarded-for", "x-forwarded-host", "x-forwarded-proto", "x-real-ip"]);

async function forward(request: Request): Promise<Response> {
  const target = apiTarget();
  if (!target.local) return new Response(null, { status: 404 });

  const { pathname, search } = new URL(request.url);
  const body = Buffer.from(await request.arrayBuffer());
  try {
    const answer = await callApi(target, {
      path: `${pathname}${search}`,
      method: request.method,
      headers: Object.fromEntries(
        [...request.headers].filter(([name]) => !PER_CONNECTION.has(name) && !CLIENT_CLAIMS.has(name)),
      ),
      body: body.length > 0 ? body : undefined,
      timeoutMs: TIMEOUT_MS,
    });
    return new Response(NO_BODY.has(answer.status) ? null : new Uint8Array(answer.body), {
      status: answer.status,
      headers: answer.headers.filter(([name]) => !PER_CONNECTION.has(name)),
    });
  } catch {
    // What the API itself answers when it cannot serve (backend LLD 11.1), so the browser reads one format.
    return Response.json(
      { title: "Service unavailable", status: 503, code: "SERVICE_UNAVAILABLE" },
      { status: 503, headers: { "Content-Type": "application/problem+json" } },
    );
  }
}

export { forward as DELETE, forward as GET, forward as PATCH, forward as POST, forward as PUT };
