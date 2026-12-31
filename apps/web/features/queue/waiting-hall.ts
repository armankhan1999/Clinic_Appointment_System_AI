import { displayFeedSchema, pairingCodeSchema, type DisplayFeed } from "@/lib/api/displays";

/*
 * The waiting-hall TV's data layer (E13-S04-T04; frontend LLD 12.5), kept apart from React so a fake clock can
 * drive it. The TV has no staff session: its device token is an httpOnly cookie the API scopes to
 * /api/v1/queue/display, so these calls use plain fetch and never the staff client, whose 401 handler would
 * send the TV to the sign-in page.
 *
 *   starting -> code      the feed answers 401: ask for a 6-digit code, show it, poll until the admin pairs
 *                         the screen, and ask again when the 10 minutes run out (AC1)
 *   starting -> showing   paired: the stream sends the feed when it changes and `alive` every 15 s; when the
 *                         browser gives the stream up, the feed is polled instead. 30 s without either and
 *                         the screen says Reconnecting with the last update time and drops the list, so an old
 *                         call is never shown as current (AC3)
 *                         once stale it also polls, so it recovers even while the stream stays silent
 *   showing -> code       the stream says `unpaired` or the feed answers 401
 *   any -> missing        the screen is revoked, already paired elsewhere or unknown (404 for a code, AC4)
 */

export const FEED_URL = "/api/v1/queue/display";
export const EVENTS_URL = "/api/v1/queue/display/events";
export const codeUrl = (screenId: string) => `/api/v1/display-devices/${encodeURIComponent(screenId)}/pairing-codes`;

/** As long as the API keeps a code (backend LLD 7.3). */
export const CODE_TTL_MS = 10 * 60_000;
/** Pairing and fallback polls; several TVs in a hall share one address and its 120 reads a minute. */
export const POLL_MS = 5_000;
export const STALE_AFTER_MS = 30_000;
/** Before asking again after a failed call or a rate limit. */
export const RETRY_MS = 15_000;
const TICK_MS = 1_000;

export type HallState =
  | { phase: "starting" }
  | { phase: "code"; code: string; expiresAt: number }
  | { phase: "showing"; feed: DisplayFeed; lastUpdate: number; stale: boolean }
  | { phase: "missing" }
  | { phase: "unreachable"; retryAt: number };

type Deps = { fetch: typeof fetch; EventSource: typeof EventSource | undefined };

/** A call that got no usable answer: offline, a server error, a rate limit or a body of the wrong shape. */
type Failed = { kind: "failed" };
type FeedResult = { kind: "feed"; feed: DisplayFeed } | { kind: "unpaired" } | Failed;
type CodeResult = { kind: "code"; code: string } | { kind: "missing" } | Failed;
const FAILED: Failed = { kind: "failed" };

export class WaitingHall {
  private state: HallState = { phase: "starting" };
  private readonly listeners = new Set<() => void>();
  private readonly timers = new Set<ReturnType<typeof setTimeout>>();
  private source: EventSource | null = null;
  /** Bumped on every phase change, so an answer to an earlier phase is dropped. */
  private epoch = 0;
  private readonly deps: Deps;

  constructor(
    private readonly screenId: string,
    deps: Partial<Deps> = {},
  ) {
    this.deps = {
      fetch: deps.fetch ?? ((input, init) => globalThis.fetch(input, init)),
      EventSource: "EventSource" in deps ? deps.EventSource : globalThis.EventSource,
    };
  }

  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  };

  readonly getState = () => this.state;

  start() {
    void this.check();
  }

  stop() {
    this.epoch += 1;
    this.reset();
  }

  /** Paired already (a reload) or not yet. */
  private async check() {
    const epoch = this.enter({ phase: "starting" });
    const result = await this.readFeed();
    if (epoch !== this.epoch) return;
    if (result.kind === "feed") this.show(result.feed);
    else if (result.kind === "unpaired") await this.newCode();
    else this.unreachable();
  }

  private async newCode() {
    const asked = this.epoch;
    const result = await this.requestCode();
    if (asked !== this.epoch) return;
    if (result.kind === "missing") {
      this.enter({ phase: "missing" });
      return;
    }
    if (result.kind === "failed") {
      this.unreachable();
      return;
    }
    const expiresAt = Date.now() + CODE_TTL_MS;
    const epoch = this.enter({ phase: "code", code: result.code, expiresAt });
    this.every(epoch, POLL_MS, async () => {
      // A failed poll only delays pairing: the next one asks again, and a new code is asked for on expiry.
      const feed = await this.readFeed();
      if (epoch !== this.epoch) return;
      if (feed.kind === "feed") this.show(feed.feed);
      else if (Date.now() >= expiresAt) await this.newCode();
    });
  }

  private show(feed: DisplayFeed) {
    const epoch = this.enter({ phase: "showing", feed, lastUpdate: Date.now(), stale: false });
    let polling = false;
    const poll = () => {
      if (polling) return;
      polling = true;
      this.poll(epoch);
    };
    this.every(epoch, TICK_MS, () => {
      const state = this.state;
      if (state.phase !== "showing") return;
      const stale = Date.now() - state.lastUpdate > STALE_AFTER_MS;
      if (stale !== state.stale) this.set({ ...state, stale });
      // A stream the browser keeps retrying may stay silent after the network is back; the feed does not.
      if (stale) poll();
    });
    const Source = this.deps.EventSource;
    if (Source === undefined) {
      poll();
      return;
    }
    const source = new Source(EVENTS_URL);
    this.source = source;
    source.addEventListener("feed", (event) => {
      const parsed = displayFeedSchema.safeParse(parseJson((event as MessageEvent<string>).data));
      if (epoch === this.epoch && parsed.success) this.fresh(parsed.data);
    });
    source.addEventListener("alive", () => {
      if (epoch === this.epoch) this.fresh(null);
    });
    source.addEventListener("unpaired", () => {
      if (epoch === this.epoch) void this.check();
    });
    source.addEventListener("error", () => {
      // The browser reconnects by itself unless it gave up (a 401 or a proxy that does not stream).
      if (epoch !== this.epoch || source.readyState !== Source.CLOSED) return;
      this.source = null;
      poll();
    });
  }

  private poll(epoch: number) {
    this.every(epoch, POLL_MS, async () => {
      // A failed poll changes nothing: 30 s without data shows Reconnecting, and the next poll tries again.
      const result = await this.readFeed();
      if (epoch !== this.epoch) return;
      if (result.kind === "feed") this.fresh(result.feed);
      else if (result.kind === "unpaired") void this.check();
    });
  }

  /** New data, or null for "still alive, nothing changed". */
  private fresh(feed: DisplayFeed | null) {
    const state = this.state;
    if (state.phase !== "showing") return;
    this.set({ phase: "showing", feed: feed ?? state.feed, lastUpdate: Date.now(), stale: false });
  }

  private unreachable() {
    const epoch = this.enter({ phase: "unreachable", retryAt: Date.now() + RETRY_MS });
    this.after(epoch, RETRY_MS, () => void this.check());
  }

  private async readFeed(): Promise<FeedResult> {
    const response = await this.call(FEED_URL, { cache: "no-store" });
    if (response === null) return FAILED;
    if (response.status === 401) return { kind: "unpaired" };
    if (!response.ok) return FAILED;
    const parsed = displayFeedSchema.safeParse(await response.json().catch(() => null));
    return parsed.success ? { kind: "feed", feed: parsed.data } : FAILED;
  }

  private async requestCode(): Promise<CodeResult> {
    const response = await this.call(codeUrl(this.screenId), { method: "POST", cache: "no-store" });
    if (response === null) return FAILED;
    if (response.status === 404) return { kind: "missing" };
    if (!response.ok) return FAILED;
    const parsed = pairingCodeSchema.safeParse(await response.json().catch(() => null));
    return parsed.success ? { kind: "code", code: parsed.data.code } : FAILED;
  }

  /** The response, or null when the network gave none (fetch rejects only then). */
  private async call(url: string, init: RequestInit): Promise<Response | null> {
    return this.deps.fetch(url, { credentials: "same-origin", ...init }).catch(() => null);
  }

  private enter(state: HallState): number {
    this.epoch += 1;
    this.reset();
    this.set(state);
    return this.epoch;
  }

  private set(state: HallState) {
    this.state = state;
    this.listeners.forEach((listener) => listener());
  }

  private reset() {
    this.timers.forEach((timer) => clearTimeout(timer));
    this.timers.clear();
    this.source?.close();
    this.source = null;
  }

  private after(epoch: number, ms: number, run: () => void) {
    const timer = setTimeout(() => {
      this.timers.delete(timer);
      if (epoch === this.epoch) run();
    }, ms);
    this.timers.add(timer);
  }

  /** `run` every `ms` within this phase, one at a time: the next waits for the last to finish. */
  private every(epoch: number, ms: number, run: () => void | Promise<void>) {
    this.after(epoch, ms, () => {
      void Promise.resolve(run()).finally(() => {
        if (epoch === this.epoch) this.every(epoch, ms, run);
      });
    });
  }
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}
