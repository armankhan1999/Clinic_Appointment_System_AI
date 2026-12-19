import { randomUUID } from "node:crypto";

import { errorFromResponse } from "@slotsense/api-client/client";
import { z } from "zod";

import { API_PREFIX, apiTarget, callApi } from "@/lib/patient-api";

/** What the API tells anyone about the hospital of a host (`TenantView` in clinic/platform/api/patient.py). */
const tenantSchema = z.object({
  name: z.string().trim().min(1),
  phone: z.string().trim(),
  address: z.string().trim(),
  front_desk_hours: z.string().trim(),
  default_locale: z.string(),
});

const siteSchema = z.discriminatedUnion("state", [
  z.object({ state: z.literal("open"), tenant: tenantSchema }),
  /** Not a hospital's address, or one we must not speak about: the API never says which (P8-S02-AC3). */
  z.object({ state: z.literal("unknown") }),
  z.object({ state: z.literal("unavailable"), code: z.string(), reference: z.string() }),
]);

export type Tenant = z.infer<typeof tenantSchema>;
export type Site = z.infer<typeof siteSchema>;

export const SITE_STATUS: Record<Site["state"], number> = { open: 200, unknown: 404, unavailable: 503 };

const CACHE_MS = 60_000; // LLD 12.2
const MAX_HOSTS = 500; // anyone can send any Host header
const TIMEOUT_MS = 6_000; // the API gives up on its database after 5 s and then answers with a request id

const sites = new Map<string, { site: Promise<Site>; expires: number }>();

/** The hospital site of a host. Visitors who arrive together share one question to the API. */
export async function siteAt(host: string): Promise<Site> {
  const known = sites.get(host);
  if (known !== undefined && known.expires > Date.now()) return known.site;

  const site = askApi(host);
  sites.delete(host); // so that it is added last: the first entry is always the oldest
  sites.set(host, { site, expires: Date.now() + CACHE_MS });
  if (sites.size > MAX_HOSTS) {
    const [oldest] = sites.keys();
    sites.delete(oldest);
  }
  // A failure is not remembered: the next visitor asks again.
  if ((await site).state === "unavailable" && sites.get(host)?.site === site) sites.delete(host);
  return site;
}

async function askApi(host: string): Promise<Site> {
  const requestId = randomUUID();
  const failed = (reason: string, status: number | null, answered?: { code: string; requestId: string | null }): Site => {
    const reference = answered?.requestId ?? requestId;
    // One JSON line, as the backend logs. No exception text: it can hold addresses inside the network.
    console.error(JSON.stringify({ level: "error", event: "tenant_lookup_failed", code: reason, status, host, request_id: reference }));
    // To the visitor, an API that gives no usable answer is a service that is down, whatever the reason.
    return { state: "unavailable", code: answered?.code ?? "SERVICE_UNAVAILABLE", reference };
  };

  const target = apiTarget();
  let answer;
  try {
    answer = await callApi(target, {
      path: `${API_PREFIX}/tenant`,
      headers: { Host: host, Accept: "application/json", "X-Request-ID": requestId },
      timeoutMs: TIMEOUT_MS,
    });
  } catch (error) {
    return failed(error instanceof Error && error.name === "AbortError" ? "TIMEOUT" : "NETWORK_ERROR", null);
  }

  const { status } = answer;
  const header = (name: string) => answer.headers.find(([each]) => each === name)?.[1] ?? null;
  const payload = parseJson(answer.body.toString("utf8"));
  if (status === 200) {
    const tenant = tenantSchema.safeParse(payload);
    return tenant.success ? { state: "open", tenant: tenant.data } : failed("BAD_RESPONSE", status);
  }
  const error = errorFromResponse(status, payload, header("x-request-id"));
  // Only the patient API's own answer means "no such hospital". Another 404 is a wrong address for the API.
  const isProblem = header("content-type")?.startsWith("application/problem+json") ?? false;
  if (status === 404) return isProblem ? { state: "unknown" } : failed("BAD_RESPONSE", status);
  return failed(error.code, status, error);
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}

/*
 * proxy.ts hands the site to the pages in a request header, the way Next.js documents for it. The proxy writes it on
 * every request it lets through, so a visitor cannot send their own.
 */
export const SITE_HEADER = "x-slotsense-site";

export const encodeSite = (site: Site): string => Buffer.from(JSON.stringify(site), "utf8").toString("base64url");

export function decodeSite(value: string | null): Site {
  return siteSchema.parse(parseJson(Buffer.from(value ?? "", "base64url").toString("utf8")));
}
