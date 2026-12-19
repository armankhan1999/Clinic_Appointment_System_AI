import http from "node:http";
import type { AddressInfo } from "node:net";

import { onTestFinished, vi } from "vitest";

import type { Site, Tenant } from "@/lib/site";

export interface Seen {
  method: string;
  url: string;
  headers: http.IncomingHttpHeaders;
  body: string;
}
export type Answer = { status?: number; headers?: http.OutgoingHttpHeaders; body?: unknown; hang?: boolean };

/** What GET /tenant answers, copied from apps/backend/tests/integration/test_patient_api.py. */
export const SUNRISE = {
  name: "Sunrise Hospitals",
  phone: "+91 22 5550 0100",
  address: "1 Hill Road, Mumbai",
  front_desk_hours: "Mon to Sat, 8 am to 8 pm",
  timezone: "Asia/Kolkata",
  default_locale: "hi",
};

/** The same hospital as lib/site.ts keeps it. */
export const SUNRISE_TENANT: Tenant = {
  name: "Sunrise Hospitals",
  phone: "+91 22 5550 0100",
  address: "1 Hill Road, Mumbai",
  front_desk_hours: "Mon to Sat, 8 am to 8 pm",
  default_locale: "hi",
};
export const OPEN_SITE: Site = { state: "open", tenant: SUNRISE_TENANT };

export const problem = (status: number, code: string, requestId = "req-from-api"): Answer => ({
  status,
  headers: { "Content-Type": "application/problem+json", "X-Request-ID": requestId },
  body: { type: "about:blank", title: "Problem", status, code, request_id: requestId },
});

/** A real HTTP server in the place of the API, so a test sees exactly what reached it. Sets API_PORT to it. */
export async function apiServer(answer: (seen: Seen) => Answer): Promise<Seen[]> {
  const seen: Seen[] = [];
  const server = http.createServer((request, response) => {
    let body = "";
    request.on("data", (chunk) => (body += chunk));
    request.on("end", () => {
      const each = { method: request.method ?? "", url: request.url ?? "", headers: request.headers, body };
      seen.push(each);
      const { status = 200, headers = {}, body: answered, hang } = answer(each);
      if (hang) return;
      response.writeHead(status, { "Content-Type": "application/json", ...headers });
      response.end(answered === undefined ? undefined : JSON.stringify(answered));
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  onTestFinished(() => {
    server.closeAllConnections();
    server.close();
  });
  vi.stubEnv("API_PORT", String((server.address() as AddressInfo).port));
  return seen;
}
