import { z } from "zod";

import { ApiError } from "./errors";

/*
 * Same-origin API client, one instance per app (createApiClient below). The browser only ever calls the
 * app's own origin; /api/* reaches FastAPI through a rewrite or the edge. The session lives in an
 * HttpOnly cookie that JavaScript cannot read; the CSRF token is kept in memory
 * only (never localStorage/sessionStorage) and re-read from GET /auth/me.
 */

const DEFAULT_TIMEOUT_MS = 15_000;
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
export type QueryValue = string | number | boolean | null | undefined;

export interface RequestOptions {
  method?: Method;
  query?: Record<string, QueryValue>;
  body?: unknown;
  signal?: AbortSignal;
  timeoutMs?: number;
  /** False for POST /auth/login, where 401 means wrong credentials rather than an expired session. */
  redirectOn401?: boolean;
  /** False for POST /auth/login, which happens before a CSRF token exists. */
  csrf?: boolean;
}

/*
 * Reads sent without user input in the last minute (the 30 s auto-refresh on an
 * unattended screen) are marked as background, so they do not keep the session's
 * 60-minute idle timeout from expiring.
 */
const BACKGROUND_AFTER_MS = 60_000;
let lastUserInput = Date.now();

export function noteUserInput(at: number = Date.now()): void {
  lastUserInput = at;
}

if (typeof window !== "undefined") {
  for (const type of ["pointerdown", "keydown", "wheel", "touchstart"] as const) {
    window.addEventListener(type, () => noteUserInput(), { capture: true, passive: true });
  }
}

/** What every app's GET /auth/me answer contains; each app's own schema adds the rest. */
interface SessionBody {
  csrf_token: string;
}

export interface ApiClientOptions<S extends SessionBody> {
  /** Path prefix of this app's API, for example "/api/v1". */
  basePath: string;
  sessionSchema: z.ZodType<S>;
  /** What must stay the same for a write to be repeated after a CSRF refresh: the same person, still signed in. */
  identityOf: (session: S) => string;
}

interface ClientState<S extends SessionBody> extends ApiClientOptions<S> {
  csrfToken: string | null;
  sessionRefresh: Promise<S> | null;
  unauthenticatedHandler: (() => void) | null;
  sessionUserSource: (() => string | null) | null;
  sessionChangedHandler: (() => void) | null;
}

const envelopeSchema = z.object({
  error: z.object({
    code: z.string().min(1),
    message: z.string().nullish(),
    request_id: z.string().nullish(),
    details: z.record(z.string(), z.unknown()).nullish(),
  }),
});

/** RFC 9457 problem details (ADR-222). Endpoints move to it one at a time, so both formats are read. */
const problemSchema = z.object({
  code: z.string().min(1),
  title: z.string(),
  detail: z.string().nullish(),
  request_id: z.string().nullish(),
});

const STATUS_FALLBACK_CODES: Record<number, string> = {
  400: "VALIDATION_ERROR",
  401: "UNAUTHENTICATED",
  403: "FORBIDDEN",
  404: "NOT_FOUND",
  409: "CONFLICT",
  422: "VALIDATION_ERROR",
  423: "ACCOUNT_LOCKED",
  429: "RATE_LIMITED",
};

const UNREACHABLE_MESSAGE =
  "The clinic server isn't answering. Try again in a moment. If it keeps happening, ask your admin to check the server.";

function buildUrl(basePath: string, path: string, query?: Record<string, QueryValue>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value === null || value === undefined || value === "") continue;
    params.set(key, String(value));
  }
  const search = params.toString();
  return `${basePath}${path}${search ? `?${search}` : ""}`;
}

export function errorFromResponse(status: number, payload: unknown, headerRequestId: string | null): ApiError {
  const parsed = envelopeSchema.safeParse(payload);
  if (parsed.success) {
    const { code, message, request_id, details } = parsed.data.error;
    return new ApiError({
      status,
      code,
      message,
      requestId: request_id ?? headerRequestId,
      details: details ?? null,
    });
  }
  const problem = problemSchema.safeParse(payload);
  if (problem.success) {
    const { code, detail, request_id } = problem.data;
    return new ApiError({ status, code, message: detail, requestId: request_id ?? headerRequestId });
  }
  const code = STATUS_FALLBACK_CODES[status] ?? "ERROR";
  return new ApiError({
    status,
    code,
    message: status >= 500 ? UNREACHABLE_MESSAGE : null,
    requestId: headerRequestId,
  });
}

function reportBadResponse(path: string, requestId: string | null, issues: z.core.$ZodIssue[]): void {
  // Paths and issue codes only: response values can contain patient names and phones.
  console.error("[api] response did not match the contract", {
    path,
    requestId,
    issues: issues.slice(0, 10).map((issue) => ({ path: issue.path.join("."), code: issue.code })),
  });
}

async function send<S extends SessionBody>(
  client: ClientState<S>,
  path: string,
  options: RequestOptions,
): Promise<{ response: Response; text: string }> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (UNSAFE_METHODS.has(method) && options.csrf !== false) {
    headers["X-CSRF-Token"] = client.csrfToken ?? (await refreshSession(client)).csrf_token;
  }
  if (method === "GET" && Date.now() - lastUserInput > BACKGROUND_AFTER_MS) {
    headers["X-Background-Refresh"] = "1";
  }

  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, options.timeoutMs ?? DEFAULT_TIMEOUT_MS);
  const forwardAbort = () => controller.abort();
  options.signal?.addEventListener("abort", forwardAbort, { once: true });

  try {
    const response = await fetch(buildUrl(client.basePath, path, options.query), {
      method,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      credentials: "same-origin",
      cache: "no-store",
      signal: controller.signal,
    });
    const text = await response.text();
    return { response, text };
  } catch (error) {
    if (options.signal?.aborted) throw error;
    if (timedOut) throw new ApiError({ status: 0, code: "TIMEOUT" });
    throw new ApiError({ status: 0, code: "NETWORK_ERROR" });
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener("abort", forwardAbort);
  }
}

async function execute<S extends SessionBody>(
  client: ClientState<S>,
  path: string,
  options: RequestOptions,
  isRetry = false,
): Promise<{ payload: unknown; requestId: string | null; status: number }> {
  const method = options.method ?? "GET";
  const { response, text } = await send(client, path, options);
  const requestId = response.headers.get("X-Request-ID");

  let payload: unknown = undefined;
  let parsedJson = false;
  if (text) {
    try {
      payload = JSON.parse(text);
      parsedJson = true;
    } catch {
      payload = undefined;
    }
  }

  if (!response.ok) {
    const error = errorFromResponse(response.status, payload, requestId);
    if (response.status === 401 && options.redirectOn401 !== false) {
      client.csrfToken = null;
      client.unauthenticatedHandler?.();
    }
    // A stale CSRF token (e.g. after signing in again in another tab) yields 403 with reason "csrf".
    // The server rejected the write without acting, so refreshing the token and retrying once is safe.
    const staleToken = response.status === 403 && error.details?.reason === "csrf";
    if (staleToken && UNSAFE_METHODS.has(method) && options.csrf !== false && !isRetry) {
      client.csrfToken = null;
      const shownUserId = client.sessionUserSource?.() ?? null;
      const fresh = await refreshSession(client);
      // The cookie can belong to someone else now (another sign-in in another tab). Retrying would
      // run this write as that person while the screen still shows the first one, so stop instead.
      if (shownUserId !== null && client.identityOf(fresh) !== shownUserId) {
        client.csrfToken = null;
        client.sessionChangedHandler?.();
        throw new ApiError({
          status: 403,
          code: "SESSION_CHANGED",
          message: "Someone else signed in on this computer in another tab. Reloading to show their account; nothing was saved.",
          requestId,
        });
      }
      return execute(client, path, options, true);
    }
    throw error;
  }

  if (response.status !== 204 && !parsedJson) {
    throw new ApiError({ status: response.status, code: "BAD_RESPONSE", requestId });
  }
  return { payload, requestId, status: response.status };
}

async function requestJson<S extends SessionBody, T>(
  client: ClientState<S>,
  path: string,
  schema: z.ZodType<T>,
  options: RequestOptions,
): Promise<T> {
  const { payload, requestId } = await execute(client, path, options);
  const result = schema.safeParse(payload);
  if (!result.success) {
    reportBadResponse(path, requestId, result.error.issues);
    throw new ApiError({ status: 200, code: "BAD_RESPONSE", requestId });
  }
  return result.data;
}

async function fetchSession<S extends SessionBody>(client: ClientState<S>, signal?: AbortSignal): Promise<S> {
  const session = await requestJson(client, "/auth/me", client.sessionSchema, { signal });
  client.csrfToken = session.csrf_token;
  return session;
}

/** One shared GET /auth/me at a time (several writes may need a token at once). */
function refreshSession<S extends SessionBody>(client: ClientState<S>): Promise<S> {
  client.sessionRefresh ??= fetchSession(client).finally(() => {
    client.sessionRefresh = null;
  });
  return client.sessionRefresh;
}

/**
 * One app's client. Each instance keeps its own CSRF token and handlers, so a page never mixes the
 * sessions of two APIs.
 */
export function createApiClient<S extends SessionBody>(options: ApiClientOptions<S>) {
  const client: ClientState<S> = {
    ...options,
    csrfToken: null,
    sessionRefresh: null,
    unauthenticatedHandler: null,
    sessionUserSource: null,
    sessionChangedHandler: null,
  };

  return {
    buildUrl: (path: string, query?: Record<string, QueryValue>): string => buildUrl(client.basePath, path, query),

    /** Sends a request and validates the JSON response against `schema`. */
    apiRequest: <T>(path: string, schema: z.ZodType<T>, request: RequestOptions = {}): Promise<T> =>
      requestJson(client, path, schema, request),

    /** Sends a request whose success response has no body (204). */
    apiRequestNoContent: async (path: string, request: RequestOptions = {}): Promise<void> => {
      await execute(client, path, request);
    },

    /** GET /auth/me; also stores the CSRF token for later writes. */
    fetchSession: (signal?: AbortSignal): Promise<S> => fetchSession(client, signal),

    getCsrfToken: (): string | null => client.csrfToken,

    setCsrfToken(token: string | null): void {
      client.csrfToken = token;
    },

    /** Registers the app-wide reaction to a 401 (redirect to /login). Returns an unregister function. */
    setUnauthenticatedHandler(handler: (() => void) | null): () => void {
      client.unauthenticatedHandler = handler;
      return () => {
        if (client.unauthenticatedHandler === handler) client.unauthenticatedHandler = null;
      };
    },

    /**
     * Tells the client whose session the app is currently showing, in the terms of `identityOf`. Used so a
     * CSRF retry never runs as a different user. Returns an unregister function.
     */
    setSessionUserSource(source: (() => string | null) | null): () => void {
      client.sessionUserSource = source;
      return () => {
        if (client.sessionUserSource === source) client.sessionUserSource = null;
      };
    },

    /** Registers the app-wide reaction when the cookie now belongs to another user (clear and reload). */
    setSessionChangedHandler(handler: (() => void) | null): () => void {
      client.sessionChangedHandler = handler;
      return () => {
        if (client.sessionChangedHandler === handler) client.sessionChangedHandler = null;
      };
    },
  };
}
