import { randomUUID } from "node:crypto";

import { errorFromResponse } from "@slotsense/api-client/client";
import { headers } from "next/headers";
import type { z } from "zod";

import { API_PREFIX, apiTarget, callApi } from "@/lib/patient-api";
import type { Read } from "@/lib/signed-in";

const TIMEOUT_MS = 6_000; // the API gives up on its database after 5 s and then answers with a request id

export type PublicRead<T> = Read<T> | { state: "missing" };

/** Data anyone may see, such as the doctor directory: read on the server for the visitor's host, without a session. */
export async function readPublic<T>(path: string, schema: z.ZodType<T>): Promise<PublicRead<T>> {
  const requestId = randomUUID();
  const failed = (code: string, reference: string = requestId): PublicRead<T> => {
    // One JSON line, as the backend logs; no path, which holds what the visitor searched for.
    console.error(JSON.stringify({ level: "error", event: "patient_public_read_failed", code, request_id: reference }));
    return { state: "failed", code, reference };
  };

  let answer;
  try {
    answer = await callApi(apiTarget(), {
      path: `${API_PREFIX}${path}`,
      headers: { Host: (await headers()).get("host") ?? "", Accept: "application/json", "X-Request-ID": requestId },
      timeoutMs: TIMEOUT_MS,
    });
  } catch (error) {
    return failed(error instanceof Error && error.name === "AbortError" ? "TIMEOUT" : "NETWORK_ERROR");
  }
  if (answer.status === 404) return { state: "missing" };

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
