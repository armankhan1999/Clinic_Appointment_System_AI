import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  POLL_MS,
  STATUS_EVENT,
  intentEventsUrl,
  keepsKey,
  reasonOf,
  useCounterIntent,
} from "@/features/payments/counter-api";
import { queryKeys } from "@/lib/query";
import { ApiError } from "@slotsense/api-client/errors";

/* E19-S05-T03 (AC2, AC4): Paid reaches the counter by the stream or, without it, by 5 s polling; a QR request
 * with no answer is retried with its key, a refused one never is. */

const getIntent = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/payments", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/payments")>()),
  getIntent,
}));

class FakeEventSource {
  static opened: FakeEventSource[] = [];
  readonly url: string;
  closed = false;
  private listeners = new Map<string, Set<() => void>>();

  constructor(url: string) {
    this.url = url;
    FakeEventSource.opened.push(this);
  }

  addEventListener(type: string, listener: () => void) {
    const set = this.listeners.get(type) ?? new Set();
    set.add(listener);
    this.listeners.set(type, set);
  }

  removeEventListener(type: string, listener: () => void) {
    this.listeners.get(type)?.delete(listener);
  }

  emit(type: string) {
    this.listeners.get(type)?.forEach((listener) => listener());
  }

  close() {
    this.closed = true;
  }
}

const detail = (status: string, version: number) => ({
  intent: {
    id: "int-1",
    purpose: "counter",
    status,
    channel: "counter_qr",
    amount_paise: 80_000,
    currency: "INR",
    appointment_id: "apt-1",
    appointment_ref: "A-1",
    branch_id: null,
    expires_at: "2026-12-24T10:15:00Z",
    link_sent: false,
    link_cancel_pending: false,
    created_at: "2026-12-24T10:00:00Z",
    version,
  },
  payments: [],
  refunds: [],
});

function setup(withStream: boolean) {
  if (withStream) vi.stubGlobal("EventSource", FakeEventSource);
  else vi.stubGlobal("EventSource", undefined);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(client, "invalidateQueries");
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const hook = renderHook(() => useCounterIntent("int-1"), { wrapper });
  return { hook, invalidate };
}

afterEach(() => {
  FakeEventSource.opened = [];
  getIntent.mockReset();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("useCounterIntent", () => {
  it("reads the intent again when the stream says it changed, and closes the stream once it is paid", async () => {
    getIntent.mockResolvedValueOnce(detail("link_sent", 1)).mockResolvedValue(detail("paid", 2));
    const { hook, invalidate } = setup(true);
    await waitFor(() => expect(hook.result.current.query.data?.intent.status).toBe("link_sent"));
    const [source] = FakeEventSource.opened;
    expect(source?.url).toBe(intentEventsUrl("int-1"));
    act(() => source?.emit("open"));
    expect(hook.result.current.live).toBe("live");

    act(() => source?.emit(STATUS_EVENT));
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.intent("int-1") });
    await waitFor(() => expect(hook.result.current.query.data?.intent.status).toBe("paid"));
    expect(source?.closed).toBe(true);
  });

  it("polls every 5 s when the stream fails, and stops once the intent is paid", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getIntent
      .mockResolvedValueOnce(detail("link_sent", 1))
      .mockResolvedValueOnce(detail("link_sent", 1))
      .mockResolvedValue(detail("paid", 2));
    const { hook } = setup(true);
    await waitFor(() => expect(getIntent).toHaveBeenCalledTimes(1));
    act(() => FakeEventSource.opened[0]?.emit("error"));
    expect(hook.result.current.live).toBe("fallback");

    await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
    await waitFor(() => expect(getIntent).toHaveBeenCalledTimes(2));
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
    await waitFor(() => expect(hook.result.current.query.data?.intent.status).toBe("paid"));
    const calls = getIntent.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS * 3));
    expect(getIntent.mock.calls.length).toBe(calls);
  });

  it("polls without a stream when the browser has no EventSource", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    getIntent.mockResolvedValue(detail("link_sent", 1));
    const { hook } = setup(false);
    await waitFor(() => expect(getIntent).toHaveBeenCalledTimes(1));
    expect(hook.result.current.live).toBe("fallback");
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS));
    await waitFor(() => expect(getIntent).toHaveBeenCalledTimes(2));
  });
});

describe("a QR request that failed", () => {
  it("is sent again with its key only when no answer came", () => {
    expect(keepsKey(new ApiError({ status: 0, code: "TIMEOUT" }))).toBe(true);
    expect(keepsKey(new ApiError({ status: 0, code: "NETWORK_ERROR" }))).toBe(true);
    expect(keepsKey(new ApiError({ status: 504, code: "UPSTREAM_TIMEOUT" }))).toBe(false);
    expect(keepsKey(new ApiError({ status: 502, code: "PAYMENT_REJECTED" }))).toBe(false);
  });

  it("names the refusal's reason, such as a gateway that cannot make a QR", () => {
    const refused = new ApiError({ status: 409, code: "CONFLICT", details: { reason: "qr_not_supported" } });
    expect(reasonOf(refused)).toBe("qr_not_supported");
    expect(reasonOf(new ApiError({ status: 500, code: "ERROR" }))).toBeNull();
  });
});
