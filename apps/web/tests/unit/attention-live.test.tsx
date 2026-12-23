import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ATTENTION_EVENTS_URL, useAttentionLive } from "@/features/today/use-attention-live";
import { queryKeys } from "@/lib/query";

/* E01-S06-T03 (AC1, AC4): the attention stream reconnects, and the page never names a branch it subscribes to. */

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

function setup() {
  vi.stubGlobal("EventSource", FakeEventSource);
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const hook = renderHook(() => useAttentionLive(), { wrapper });
  return { hook, invalidate };
}

afterEach(() => {
  FakeEventSource.opened = [];
  vi.unstubAllGlobals();
});

describe("useAttentionLive", () => {
  it("goes live, falls back on an error and is live again when the browser reconnects", () => {
    const { hook } = setup();
    const [source] = FakeEventSource.opened;
    expect(hook.result.current).toBe("connecting");
    act(() => source?.emit("open"));
    expect(hook.result.current).toBe("live");
    act(() => source?.emit("error"));
    expect(hook.result.current).toBe("fallback");
    act(() => source?.emit("open"));
    expect(hook.result.current).toBe("live");
  });

  it("asks for one stream whose scope the server decides, never a branch topic", () => {
    setup();
    expect(FakeEventSource.opened.map((source) => source.url)).toEqual([ATTENTION_EVENTS_URL]);
    expect(ATTENTION_EVENTS_URL).not.toMatch(/[?&](topics|branch)/);
  });

  it("refreshes the attention panel on an event and closes the stream on unmount", () => {
    const { hook, invalidate } = setup();
    const [source] = FakeEventSource.opened;
    act(() => source?.emit("attention"));
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.attention });
    hook.unmount();
    expect(source?.closed).toBe(true);
  });
});
