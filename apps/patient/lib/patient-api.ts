import http from "node:http";

import { localApiOrigin } from "@slotsense/config/local-api";

export { API_PREFIX } from "@/lib/api-prefix";

export interface ApiTarget {
  origin: URL;
  /** The API of this machine, so this server also forwards the browser's /api calls; the edge does it in the cloud. */
  local: boolean;
}

/** Where this server reaches the patient API. Throws when nothing says where that is. */
export function apiTarget(): ApiTarget {
  const port = process.env.API_PORT;
  const origin = process.env.API_ORIGIN;
  if (port !== undefined) return { origin: new URL(localApiOrigin(port)), local: true };
  if (origin !== undefined) return { origin: privateOrigin(origin), local: false };
  if (process.env.NODE_ENV === "development") return { origin: new URL(localApiOrigin("8000")), local: true };
  throw new Error("Set API_ORIGIN (the API's address inside the network) or API_PORT (an API on this machine)");
}

function privateOrigin(value: string): URL {
  const url = URL.canParse(value) ? new URL(value) : null;
  if (url?.protocol !== "http:" || url.origin !== value) {
    throw new Error("API_ORIGIN must be an origin such as http://api.internal:8000, without a path or credentials");
  }
  return url;
}

export interface ApiCall {
  path: string;
  /** Must hold the visitor's Host: the API finds the hospital by it and reads no other header for it (LLD 12.2). */
  headers: Record<string, string>;
  method?: string;
  body?: Buffer;
  timeoutMs: number;
}

export interface ApiAnswer {
  status: number;
  headers: [string, string][];
  body: Buffer;
}

/** One call to the API. `node:http`, because `fetch` silently replaces a Host header with the address it calls. */
export function callApi({ origin }: ApiTarget, { path, headers, method = "GET", body, timeoutMs }: ApiCall): Promise<ApiAnswer> {
  return new Promise((resolve, reject) => {
    const request = http.request(
      {
        hostname: origin.hostname,
        port: origin.port || 80,
        path,
        method,
        headers,
        // A kept connection could be one the API has just closed: calls are a minute apart (lib/site.ts).
        agent: false,
        signal: AbortSignal.timeout(timeoutMs),
      },
      (response) => {
        const chunks: Buffer[] = [];
        response.on("data", (chunk: Buffer) => chunks.push(chunk));
        response.on("error", reject);
        response.on("end", () =>
          resolve({
            status: response.statusCode ?? 0,
            headers: Object.entries(response.headersDistinct).flatMap(([name, values = []]) =>
              values.map((value): [string, string] => [name, value]),
            ),
            body: Buffer.concat(chunks),
          }),
        );
      },
    );
    request.on("error", reject);
    request.end(body);
  });
}
