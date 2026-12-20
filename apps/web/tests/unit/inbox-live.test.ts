import { describe, expect, it } from "vitest";

import { isOverdue, serverOffset } from "@/features/inbox/use-inbox";

/* E10-S07-AC1 and AC3: response timers run on the server's clock, never the device's. */
describe("inbox timers", () => {
  const receivedAt = Date.parse("2026-12-21T10:00:00Z");

  it("applies the server's clock when the device clock is behind", () => {
    const offset = serverOffset("2026-12-21T10:05:00Z", receivedAt);
    expect(offset).toBe(5 * 60_000);
    const serverNow = new Date(receivedAt + offset);
    expect(isOverdue({ breached: false, sla_due_at: "2026-12-21T10:04:00Z" }, serverNow)).toBe(true);
  });

  it("does not show a chat overdue early when the device clock is ahead", () => {
    const offset = serverOffset("2026-12-21T09:50:00Z", receivedAt);
    const serverNow = new Date(receivedAt + offset);
    expect(isOverdue({ breached: false, sla_due_at: "2026-12-21T09:55:00Z" }, serverNow)).toBe(false);
  });

  it("trusts the server's breach flag and ignores an unreadable server time", () => {
    expect(isOverdue({ breached: true, sla_due_at: null }, new Date(0))).toBe(true);
    expect(serverOffset("not a time", receivedAt)).toBe(0);
    expect(serverOffset(undefined, receivedAt)).toBe(0);
  });
});
