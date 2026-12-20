import { randomUUID } from "node:crypto";

import { errorFromResponse } from "@slotsense/api-client/client";
import { localePath, type Locale } from "@slotsense/i18n/locales";
import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import type { z } from "zod";

import { PAGES } from "@/lib/pages";
import { API_PREFIX, apiTarget, callApi } from "@/lib/patient-api";

/** Set by the API on a right code (clinic/identity/api/patient.py): host-only, HttpOnly, Secure. */
export const SESSION_COOKIE = "__Host-ss_pt";
export const SIGN_IN_PAGE = "/login";
const TIMEOUT_MS = 6_000; // the API gives up on its database after 5 s and then answers with a request id

export type Read<T> = { state: "ok"; data: T } | { state: "failed"; code: string; reference: string };

/** The sign-in page, which comes back to `back` after a right code. */
export const signInPath = (locale: Locale, back: string): string =>
  `${localePath(locale, SIGN_IN_PAGE)}?${new URLSearchParams({ next: back })}`;

const BACK_PAGES: ReadonlySet<string> = new Set([...PAGES].filter((page) => page !== SIGN_IN_PAGE));

/** Where to go after signing in: one of this site's pages, never an address someone put in a link. */
export function afterSignIn(wanted: string | undefined): string {
  const page = wanted ?? "";
  return BACK_PAGES.has(page) ? page : "/family";
}

/**
 * The signed-in person's data, read on the server with the visitor's own session cookie and host (frontend LLD 12.4:
 * personal data is never cached). Without a session, or with one that has ended, the visitor signs in and comes back.
 */
export async function readSignedIn<T>(path: string, schema: z.ZodType<T>, locale: Locale, back: string): Promise<Read<T>> {
  const cookie = (await cookies()).get(SESSION_COOKIE);
  if (cookie === undefined) redirect(signInPath(locale, back));

  const requestId = randomUUID();
  const failed = (code: string, reference: string = requestId): Read<T> => {
    // One JSON line, as the backend logs; no path or answer text, which could hold personal data.
    console.error(JSON.stringify({ level: "error", event: "patient_read_failed", code, request_id: reference }));
    return { state: "failed", code, reference };
  };

  let answer;
  try {
    answer = await callApi(apiTarget(), {
      path: `${API_PREFIX}${path}`,
      headers: {
        Host: (await headers()).get("host") ?? "",
        Accept: "application/json",
        Cookie: `${SESSION_COOKIE}=${cookie.value}`,
        "X-Request-ID": requestId,
      },
      timeoutMs: TIMEOUT_MS,
    });
  } catch (error) {
    return failed(error instanceof Error && error.name === "AbortError" ? "TIMEOUT" : "NETWORK_ERROR");
  }
  if (answer.status === 401) redirect(signInPath(locale, back));

  const payload = parseJson(answer.body.toString("utf8"));
  const reference = answer.headers.find(([name]) => name === "x-request-id")?.[1] ?? requestId;
  if (answer.status !== 200) return failed(errorFromResponse(answer.status, payload, reference).code, reference);
  const data = schema.safeParse(payload);
  return data.success ? { state: "ok", data: data.data } : failed("BAD_RESPONSE", reference);
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return undefined;
  }
}
