import type { Page } from "@playwright/test";
import { messagesFor } from "@slotsense/i18n/messages";

import { expect, test } from "./browser";
import { APP_PORT, CUT_OFF_PORT, HOST } from "./stack";

// P8-S01-AC4: all text changes, including errors.
const en = messagesFor("en").patient;
const hi = messagesFor("hi").patient;

/** Everything the page says that is not the hospital's own text, which the API has in one language only. */
async function ownText(page: Page): Promise<string> {
  const { name, phone, address, front_desk_hours } = await page.evaluate(async () => {
    const response = await fetch("/api/patient/v1/tenant");
    return response.ok ? response.json() : {};
  });
  let text = await page.locator("body").innerText();
  for (const own of [name, phone, address, front_desk_hours, "SlotSense AI", "English"]) if (own) text = text.replaceAll(own, "");
  return text;
}

test("the switch changes all text, and the choice lasts for the session", async ({ page, context }) => {
  await page.goto("/en");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.getByText(en.home.intro)).toBeVisible();

  await page.getByRole("navigation", { name: en.shell.language }).getByRole("link", { name: "हिन्दी" }).click();
  await expect(page).toHaveURL("/hi");
  await expect(page.locator("html")).toHaveAttribute("lang", "hi");
  await expect(page.getByText(hi.home.intro)).toBeVisible();
  expect(await ownText(page)).not.toMatch(/[A-Za-z]{2,}/);

  const [cookie] = await context.cookies();
  expect(cookie).toMatchObject({ name: "ss_lang", value: "hi", expires: -1, httpOnly: true, sameSite: "Lax" });
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("lang", "hi");
  await expect(page).toHaveURL("/");
});

test("an unknown page is a 404 in the hospital's shell and the chosen language, and leads home", async ({ page }) => {
  const missing = await page.goto("/hi/no/such/page");
  expect(missing?.status()).toBe(404);
  await expect(page.getByRole("heading", { level: 1, name: hi.notFound.title })).toBeVisible();
  expect((await page.title()).split(" | ")[0]).toBe(hi.notFound.title);
  expect(await ownText(page)).not.toMatch(/[A-Za-z]{2,}/);

  await page.getByRole("navigation", { name: hi.shell.language }).getByRole("link", { name: "English" }).click();
  await expect(page).toHaveURL("/en/no/such/page");
  await page.getByRole("link", { name: en.notFound.home }).click();
  await expect(page).toHaveURL("/en");
  await expect(page.getByText(en.home.intro)).toBeVisible();
});

test("while the API is down the page says so in the chosen language", async ({ page }) => {
  expect((await page.goto(`http://${HOST}:${CUT_OFF_PORT}/hi`))?.status()).toBe(503);
  await expect(page.getByRole("heading", { level: 1, name: hi.unavailable.title })).toBeVisible();
  await expect(page.getByText(messagesFor("hi").problems.SERVICE_UNAVAILABLE)).toBeVisible();
  const reference = page.getByText(hi.unavailable.reference).locator("span");
  await expect(reference).toHaveText(/^[0-9a-f-]{36}$/);
  const text = (await page.locator("body").innerText()).replace(await reference.innerText(), "");
  expect(text.replaceAll("SlotSense AI", "").replace(/SlotSense\s*AI/, "").replace("English", "")).not.toMatch(/[A-Za-z]{2,}/);
});

test("a host without a hospital says so in the chosen language", async ({ page }) => {
  expect((await page.goto(`http://nobody.localhost:${APP_PORT}/hi`))?.status()).toBe(404);
  await expect(page.getByRole("heading", { level: 1, name: hi.unknownSite.title })).toBeVisible();
});

test("only a Hindi page loads the Hindi font", async ({ page, cleanBrowser }) => {
  const fonts = () => cleanBrowser.requested.filter((url) => url.endsWith(".woff2"));
  const usesDevanagari = () =>
    page.evaluate(async () => {
      await document.fonts.ready;
      return [...document.fonts].some((font) => font.family.includes("Devanagari") && font.status === "loaded");
    });
  await page.goto("/en");
  expect(await usesDevanagari()).toBe(false);
  const english = fonts().length;
  await page.goto("/hi");
  expect(await usesDevanagari()).toBe(true);
  expect(fonts().length).toBeGreaterThan(english);
});
