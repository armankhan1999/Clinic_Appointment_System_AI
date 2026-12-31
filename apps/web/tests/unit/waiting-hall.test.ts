import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  CODE_TTL_MS,
  codeUrl,
  EVENTS_URL,
  FEED_URL,
  POLL_MS,
  RETRY_MS,
  STALE_AFTER_MS,
  WaitingHall,
  type HallState,
} from "@/features/queue/waiting-hall";

/* E13-S04-T04 (AC1, AC3, AC4): the TV's code refresh, pairing, staleness and revoke, on a fake clock. */

const SCREEN = "0193f5a0-0000-7000-8000-000000000001";
const FEED = {
  name: "Ground floor hall",
  rooms: ["14"],
  called: [{ label: "OPD-004", room: "14", status: "called", called_at: "2026-12-26T05:00:00Z" }],
  server_time: "2026-12-26T05:00:01Z",
};

class FakeEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static opened: FakeEventSource[] = [];
  readonly url: string;
  readyState = FakeEventSource.CONNECTING;
  private readonly listeners = new Map<string, Set<(event: MessageEvent<string>) => void>>();

  constructor(url: string) {
    this.url = url;
    FakeEventSource.opened.push(this);
  }

  addEventListener(type: string, listener: (event: MessageEvent<string>) => void) {
    const set = this.listeners.get(type) ?? new Set();
    set.add(listener);
    this.listeners.set(type, set);
  }

  emit(type: string, data = "{}") {
    this.listeners.get(type)?.forEach((listener) => listener(new MessageEvent(type, { data })));
  }

  close() {
    this.readyState = FakeEventSource.CLOSED;
  }
}

type Route = { status: number; body?: unknown } | "offline";

/** Answers by URL from a queue per URL; the last answer repeats. */
function fakeFetch(routes: Record<string, Route[]>) {
  const calls: string[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    calls.push(url);
    const queue = routes[url] ?? [];
    const next = (queue.length > 1 ? queue.shift() : queue[0]) ?? { status: 500 };
    if (next === "offline") throw new TypeError("Failed to fetch");
    return new Response(next.body === undefined ? null : JSON.stringify(next.body), {
      status: next.status,
      headers: { "content-type": "application/json" },
    });
  });
  return { fetch, calls, routes };
}

const code = (value: string) => ({ status: 201, body: { code: value, expires_at: "2026-12-26T05:10:00Z" } });

function hall(routes: Record<string, Route[]>, { streams = true } = {}) {
  const net = fakeFetch(routes);
  vi.stubGlobal("EventSource", FakeEventSource);
  const screen = new WaitingHall(SCREEN, streams ? { fetch: net.fetch } : { fetch: net.fetch, EventSource: undefined });
  const seen: HallState[] = [];
  screen.subscribe(() => seen.push(screen.getState()));
  screen.start();
  return { screen, net, seen };
}

beforeEach(() => {
  vi.useFakeTimers();
  FakeEventSource.opened = [];
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function stream(): FakeEventSource {
  const [source] = FakeEventSource.opened;
  if (!source) throw new Error("no stream was opened");
  return source;
}

describe("WaitingHall", () => {
  it("shows a code when unpaired, keeps polling, and asks for a new code when the 10 minutes run out (AC1)", async () => {
    const { screen, net } = hall({ [FEED_URL]: [{ status: 401 }], [codeUrl(SCREEN)]: [code("123456"), code("654321")] });
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getState()).toMatchObject({ phase: "code", code: "123456" });

    await vi.advanceTimersByTimeAsync(POLL_MS * 3);
    expect(net.calls.filter((url) => url === FEED_URL)).toHaveLength(4);
    expect(screen.getState()).toMatchObject({ code: "123456" });

    await vi.advanceTimersByTimeAsync(CODE_TTL_MS);
    expect(screen.getState()).toMatchObject({ phase: "code", code: "654321" });
    expect(net.calls.filter((url) => url === codeUrl(SCREEN))).toHaveLength(2);
    screen.stop();
  });

  it("starts showing calls once the admin pairs the screen, then listens to the stream", async () => {
    const { screen, net } = hall({
      [FEED_URL]: [{ status: 401 }, { status: 401 }, { status: 200, body: FEED }],
      [codeUrl(SCREEN)]: [code("123456")],
    });
    await vi.advanceTimersByTimeAsync(POLL_MS * 2);
    expect(screen.getState()).toMatchObject({ phase: "showing", stale: false, feed: { called: [{ label: "OPD-004" }] } });
    expect(FakeEventSource.opened.map((source) => source.url)).toEqual([EVENTS_URL]);
    expect(net.fetch).toHaveBeenCalledWith(codeUrl(SCREEN), expect.objectContaining({ method: "POST", credentials: "same-origin" }));
    screen.stop();
  });

  it("says Reconnecting after 30 s without data and is current again on the next sign of life (AC3)", async () => {
    const { screen } = hall({ [FEED_URL]: [{ status: 200, body: FEED }] });
    await vi.advanceTimersByTimeAsync(0);
    const source = stream();
    source.readyState = FakeEventSource.OPEN;

    await vi.advanceTimersByTimeAsync(STALE_AFTER_MS - 1_000);
    expect(screen.getState()).toMatchObject({ phase: "showing", stale: false });
    await vi.advanceTimersByTimeAsync(2_000);
    expect(screen.getState()).toMatchObject({ phase: "showing", stale: true });

    source.emit("alive", JSON.stringify({ server_time: "2026-12-26T05:01:00Z" }));
    expect(screen.getState()).toMatchObject({ stale: false });
    const next = { ...FEED, called: [{ label: "OPD-005", room: "14", status: "called", called_at: null }, ...FEED.called] };
    source.emit("feed", JSON.stringify(next));
    expect(screen.getState()).toMatchObject({ feed: { called: [{ label: "OPD-005" }, { label: "OPD-004" }] } });
    source.emit("feed", "not json");
    expect(screen.getState()).toMatchObject({ feed: { called: [{ label: "OPD-005" }, { label: "OPD-004" }] } });
    screen.stop();
  });

  it("polls once stale while the stream stays silent, and is current again when the feed answers (AC3)", async () => {
    const { screen, net } = hall({ [FEED_URL]: [{ status: 200, body: FEED }, "offline"] });
    await vi.advanceTimersByTimeAsync(0);
    stream().readyState = FakeEventSource.CONNECTING;
    await vi.advanceTimersByTimeAsync(STALE_AFTER_MS + 2_000);
    expect(screen.getState()).toMatchObject({ phase: "showing", stale: true });
    net.routes[FEED_URL] = [{ status: 200, body: FEED }];
    await vi.advanceTimersByTimeAsync(POLL_MS + 1_000);
    expect(screen.getState()).toMatchObject({ phase: "showing", stale: false });
    screen.stop();
  });

  it("polls the feed when the browser gives the stream up, and goes stale when polls fail", async () => {
    const { screen, net } = hall({ [FEED_URL]: [{ status: 200, body: FEED }] });
    await vi.advanceTimersByTimeAsync(0);
    const source = stream();
    source.readyState = FakeEventSource.CLOSED;
    source.emit("error");
    await vi.advanceTimersByTimeAsync(POLL_MS * 2);
    expect(net.calls.filter((url) => url === FEED_URL)).toHaveLength(3);
    expect(screen.getState()).toMatchObject({ phase: "showing", stale: false });

    net.routes[FEED_URL] = ["offline"];
    await vi.advanceTimersByTimeAsync(STALE_AFTER_MS + POLL_MS);
    expect(screen.getState()).toMatchObject({ phase: "showing", stale: true });
    screen.stop();
  });

  it("polls from the start where there is no EventSource", async () => {
    const { screen, net } = hall({ [FEED_URL]: [{ status: 200, body: FEED }] }, { streams: false });
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(FakeEventSource.opened).toHaveLength(0);
    expect(net.calls.filter((url) => url === FEED_URL)).toHaveLength(2);
    expect(screen.getState()).toMatchObject({ phase: "showing" });
    screen.stop();
  });

  it("leaves the calls for good when the screen is revoked (AC4)", async () => {
    const { screen } = hall({ [FEED_URL]: [{ status: 200, body: FEED }, { status: 401 }], [codeUrl(SCREEN)]: [{ status: 404 }] });
    await vi.advanceTimersByTimeAsync(0);
    stream().emit("unpaired");
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getState()).toEqual({ phase: "missing" });
    expect(stream().readyState).toBe(FakeEventSource.CLOSED);
    screen.stop();
  });

  it("says it cannot reach the server when offline, and tries again after 15 s", async () => {
    const { screen, net } = hall({ [FEED_URL]: ["offline", { status: 401 }], [codeUrl(SCREEN)]: [code("123456")] });
    await vi.advanceTimersByTimeAsync(0);
    expect(screen.getState()).toMatchObject({ phase: "unreachable" });
    await vi.advanceTimersByTimeAsync(RETRY_MS);
    expect(screen.getState()).toMatchObject({ phase: "code", code: "123456" });
    expect(net.calls.filter((url) => url === FEED_URL)).toHaveLength(2);
    screen.stop();
  });

  it("drops an answer that arrives after it was stopped", async () => {
    const { screen } = hall({ [FEED_URL]: [{ status: 200, body: FEED }] });
    screen.stop();
    await vi.advanceTimersByTimeAsync(POLL_MS);
    expect(screen.getState()).toEqual({ phase: "starting" });
    expect(FakeEventSource.opened).toHaveLength(0);
  });
});
