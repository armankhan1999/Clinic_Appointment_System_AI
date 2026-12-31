import type { Locator, Page } from "@playwright/test";
import { z } from "zod";

import { expect, test } from "./clean-browser";

import { api, cleanUp, createQueueTokens, signInAs, uniqueLetters, type QueueFixture } from "./support";

// REQUIRES THE RUNNING STACK and a plan with the OPD queue (F13). E13-S04 end to end: a branch admin creates a
// waiting-hall screen for one new room, the TV (its own 1920x1080 browser, no staff session) shows a code, the
// admin types it, and the TV shows the call in that room: one marked walk-in patient's token, marked called by
// tests.e2e_support.queue_fixture --called-room, so no real doctor's queue is called and nobody is messaged.
// AC1 pairing with a wrong code first, AC2 feed fields, AC3 Reconnecting after 30 s without data, AC4 revoke,
// AC5 token size, contrast and the 10 s language switch. Clean-up removes the screen, cancels the token, deletes
// the patient as the app does and deletes the fixture's marked doctor.

const ROOM = `E2E-${uniqueLetters(6).toUpperCase()}`;
const NAME = `E2E hall ${ROOM}`;
const created = z.object({ id: z.string(), display_path: z.string().regex(/^\/queue\/display\/[0-9a-f-]{36}$/) });
const feedBody = z.object({
  name: z.string(),
  rooms: z.array(z.string()),
  called: z.array(z.object({ label: z.string(), room: z.string().nullable(), status: z.string(), called_at: z.string().nullable() }).strict()),
  server_time: z.string(),
}).strict();

test.describe.configure({ mode: "serial" });

let rows: QueueFixture | undefined;
let screenId: string | undefined;

function fixture(): QueueFixture {
  if (!rows) throw new Error("the queue fixture did not run");
  return rows;
}

test.beforeAll(async () => {
  rows = await createQueueTokens(1, ROOM);
});

test.afterAll(async () => {
  if (!rows) return;
  const patients = rows.patients.map((each) => each.id);
  const result = await cleanUp({ patients, doctors: [rows.break_doctor.id] });
  expect(result.retired, "the patient retired with the token").toEqual(patients);
});

function rgb(colour: string): [number, number, number] {
  const match = /^rgba?\((\d+), (\d+), (\d+)/.exec(colour);
  if (!match) throw new Error(`not an rgb colour: ${colour}`);
  return [Number(match[1]), Number(match[2]), Number(match[3])];
}

/** WCAG 2.2 contrast ratio of two sRGB colours. */
function contrast(a: string, b: string): number {
  const luminance = (colour: string) => {
    const [r, g, bl] = rgb(colour).map((v) => {
      const c = v / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    }) as [number, number, number];
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
  };
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

/** Font size, text colour and the colour of the nearest painted background behind the element. */
function looks(element: Locator) {
  return element.evaluate((el) => {
    let behind: Element | null = el;
    let background = "rgba(0, 0, 0, 0)";
    while (behind && /rgba\(0, 0, 0, 0\)|transparent/.test(background)) {
      background = getComputedStyle(behind).backgroundColor;
      behind = behind.parentElement;
    }
    const style = getComputedStyle(el);
    return { size: Number.parseFloat(style.fontSize), color: style.color, background };
  });
}

/** The TV page's console errors and warnings, as clean-browser checks the admin's page; an intended 401 or 404
 * shows only as Chrome's "Failed to load resource" line, which the network checks cover. */
function problemsOf(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (message) => {
    const kind = message.type();
    if ((kind === "error" || kind === "warning") && !message.text().startsWith("Failed to load resource")) errors.push(message.text());
  });
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}

test("a branch admin pairs a waiting-hall TV, which shows its room's call and stops when removed", async ({ page, browser }, testInfo) => {
  test.skip(testInfo.project.name !== "desktop-chromium", "one TV run is enough: the TV has its own 1920x1080 browser");
  test.setTimeout(300_000);
  await signInAs(page, "admin", `/settings/branches/${fixture().branch_id}`);
  const section = page.getByRole("region", { name: "Waiting-hall screens" });
  await expect(section).toBeVisible();

  await section.getByLabel("Screen name").fill(NAME);
  await section.getByLabel(/^Rooms/).fill(`${ROOM}, bad.room`);
  await section.getByRole("button", { name: "Create screen" }).click();
  await expect(section.getByText(/Check bad\.room/), "a wrong room is named back, not dropped").toBeVisible();
  await section.getByLabel(/^Rooms/).fill(ROOM);
  const answered = page.waitForResponse((r) => r.url().endsWith("/api/v1/display-devices") && r.request().method() === "POST");
  await section.getByRole("button", { name: "Create screen" }).click();
  const response = await answered;
  expect(response.status(), "POST /display-devices").toBe(201);
  expect(response.request().headers()["idempotency-key"], "the create carries an Idempotency-Key").toMatch(/^[0-9a-f-]{36}$/);
  const screen = created.parse(await response.json());
  screenId = screen.id;
  const row = section.getByRole("listitem").filter({ hasText: NAME });
  await expect(row.getByText("Waiting for its code")).toBeVisible();

  const tvContext = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
  try {
    const tv = await tvContext.newPage();
    const tvErrors = problemsOf(tv);
    await tv.goto(screen.display_path);
    const shown = tv.getByTestId("pairing-code");
    await expect(shown).toBeVisible();
    const code = (await shown.textContent())?.replace(/\D/g, "") ?? "";
    expect(code, "a 6-digit code").toMatch(/^\d{6}$/);
    await expect(tv.getByText(/New code in \d+:\d\d/)).toBeVisible();
    const [cookie] = (await tvContext.cookies()).filter((each) => each.name === "display_device");
    expect(cookie, "the device token cookie").toMatchObject({ httpOnly: true, sameSite: "Strict", path: "/api/v1/queue/display" });

    // AC1: a wrong code is refused; the shown one pairs the screen.
    await row.getByLabel("Code on the TV").fill(code === "000000" ? "111111" : "000000");
    await row.getByRole("button", { name: "Pair screen" }).click();
    await expect(row.getByText("The screen was not paired")).toBeVisible();
    await row.getByLabel("Code on the TV").fill(code);
    await row.getByRole("button", { name: "Pair screen" }).click();
    await expect(row.getByText("Showing the queue")).toBeVisible();

    // AC2: the TV shows the call in its room, and the feed carries labels, rooms and states only.
    const [token] = fixture().tokens;
    if (!token) throw new Error("the fixture made no token");
    const feedAnswer = tv.waitForResponse((r) => r.url().endsWith("/api/v1/queue/display") && r.status() === 200);
    const latest = tv.getByTestId("latest-token");
    await expect(latest).toHaveText(token.label);
    const feed = feedBody.parse(await (await feedAnswer).json());
    expect(feed.called.map((each) => [each.label, each.room]), "only this room's call").toEqual([[token.label, ROOM]]);
    await expect(tv.getByRole("list", { name: "Earlier calls" })).toHaveCount(0);

    // AC5: token text at least 48 px with 7:1 contrast at 1920x1080, and the room label in Hindi within 10 s.
    const look = await looks(latest);
    expect(look.size, "token text size").toBeGreaterThanOrEqual(48);
    expect(contrast(look.color, look.background), "token text contrast").toBeGreaterThanOrEqual(7);
    const roomLook = await looks(tv.getByText(ROOM, { exact: true }));
    expect(roomLook.size, "room text size").toBeGreaterThanOrEqual(48);
    expect(contrast(roomLook.color, roomLook.background), "room text contrast").toBeGreaterThanOrEqual(7);
    await expect(tv.getByText("Room", { exact: true })).toBeVisible();
    await expect(tv.getByText("कक्ष", { exact: true })).toBeVisible({ timeout: 12_000 });
    await expect(tv.getByText("Room", { exact: true })).toBeVisible({ timeout: 12_000 });
    expect(tvErrors, "TV console before the network is cut").toEqual([]);

    // AC3: with the stream and the polls cut, Reconnecting with the last update time after 30 s, list cleared.
    // The feed answers until the call shows again (a dev build runs the page's effect twice), then is cut too.
    let cut = false;
    await tv.route("**/api/v1/queue/display", (route) => (cut ? route.abort() : route.continue()));
    await tv.route("**/api/v1/queue/display/events", (route) => route.abort());
    await tv.reload();
    await expect(latest).toHaveText(token.label);
    cut = true;
    const banner = tv.getByRole("alert").filter({ hasText: "Reconnecting" });
    await expect(banner).toContainText(/Reconnecting\. Last update \d{2}:\d{2}:\d{2}/, { timeout: 45_000 });
    await expect(latest, "the old call is not shown as current").toHaveCount(0);
    await tv.unrouteAll();
    await expect(banner).toHaveCount(0, { timeout: 20_000 });
    await expect(latest).toHaveText(token.label);

    // AC4: removing the screen ends it on the TV within seconds.
    await row.getByRole("button", { name: "Remove screen" }).click();
    const dialog = page.getByRole("alertdialog");
    await dialog.getByRole("button", { name: "Remove screen" }).click();
    await expect(dialog).toBeHidden();
    await expect(tv.getByRole("heading", { name: "This screen address is not in use" })).toBeVisible({ timeout: 20_000 });
    screenId = undefined;
    const list = await api(page, "GET", `/display-devices?branch_id=${fixture().branch_id}`);
    const mine = ((await list.json()) as { items: { id: string; status: string }[] }).items.find((each) => each.id === screen.id);
    expect(mine?.status, "the screen is revoked").toBe("revoked");
  } finally {
    if (screenId) await api(page, "DELETE", `/display-devices/${screenId}`);
    await tvContext.close();
  }
});
