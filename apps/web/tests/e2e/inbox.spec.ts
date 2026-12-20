import { randomUUID } from "node:crypto";

import { expect, test } from "./clean-browser";

import { api, signInAs } from "./support";

// REQUIRES THE RUNNING STACK. Read-only: nothing here writes to the database. The connect form is checked
// with a token of the wrong shape, which the page refuses before any request, so no bot is ever touched.

test.describe("staff inbox (E10-S07)", () => {
  test("front desk opens the inbox and sees each waiting chat or the empty state", async ({ page }) => {
    await signInAs(page, "receptionist", "/inbox");
    await expect(page.getByRole("heading", { level: 1, name: "Inbox" })).toBeVisible();
    const res = await api(page, "GET", "/inbox?status=waiting&mine=false");
    expect(res.status(), "GET /inbox").toBe(200);
    const body = (await res.json()) as { items: unknown[]; server_time: string };
    expect(Number.isNaN(Date.parse(body.server_time)), "server_time is an instant").toBe(false);
    if (body.items.length === 0) {
      await expect(page.getByText("Nobody is waiting")).toBeVisible();
    } else {
      await expect(page.getByRole("list", { name: "Chats waiting for a person" }).getByRole("listitem")).toHaveCount(
        body.items.length,
      );
    }
    await page.getByRole("button", { name: "Mine" }).click();
    await expect(page.getByRole("button", { name: "Mine" })).toHaveAttribute("aria-pressed", "true");
  });

  test("a chat that is not in reach reads as not found", async ({ page }) => {
    await signInAs(page, "receptionist", `/inbox/${randomUUID()}`);
    await expect(page.getByRole("alert").filter({ hasText: "Couldn't load this chat" })).toBeVisible();
  });
});

test.describe("messaging channels (E03-S08, E03-S11)", () => {
  test("an admin sees the channels page and a malformed bot token is refused before sending", async ({ page }) => {
    let connectCalls = 0;
    page.on("request", (request) => {
      if (request.method() === "POST" && new URL(request.url()).pathname === "/api/v1/channel-accounts/telegram") {
        connectCalls += 1;
      }
    });
    await signInAs(page, "admin", "/settings/channels");
    await expect(page.getByRole("heading", { level: 1, name: "Messaging channels" })).toBeVisible();
    const res = await api(page, "GET", "/channel-accounts");
    expect(res.status(), "GET /channel-accounts").toBe(200);
    const { items } = (await res.json()) as { items: { channel: string; status: string }[] };
    if (items.length > 0) {
      await expect(page.getByRole("list", { name: "Connected channels" }).getByRole("listitem")).toHaveCount(items.length);
    }
    const templates = await api(page, "GET", "/message-templates");
    expect(templates.status(), "GET /message-templates").toBe(200);
    expect(Array.isArray(((await templates.json()) as { items: unknown }).items), "templates list").toBe(true);
    const hasBot = items.some((item) => item.channel === "telegram" && item.status !== "disabled");
    test.skip(hasBot, "A Telegram bot is already connected, so the connect form is hidden.");
    await page.getByLabel("Bot token").fill("not-a-bot-token");
    await page.getByRole("button", { name: "Connect bot" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "does not look like a bot token" })).toBeVisible();
    await expect(page.getByLabel("Bot token")).toHaveAttribute("aria-invalid", "true");
    expect(connectCalls, "no request leaves with a malformed token").toBe(0);
  });

  test("front desk is refused the channels page and its API", async ({ page }) => {
    await signInAs(page, "receptionist", "/settings/channels");
    await expect(page.getByText("You don't have access to this")).toBeVisible();
    await expect(page.getByRole("link", { name: "Messaging channels" })).toHaveCount(0);
    expect((await api(page, "GET", "/channel-accounts")).status(), "GET /channel-accounts as front desk").toBe(403);
    expect((await api(page, "GET", "/message-templates")).status(), "GET /message-templates as front desk").toBe(403);
  });
});
