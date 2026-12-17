import { expect, test } from "./browser";
import { APP_PORT, CUT_OFF_PORT, HOST } from "./stack";

// P8-S01-AC1. That no other origin is asked for anything is checked after every test (browser.ts).
test("the page is the hospital's own, and /api on the same origin reaches the patient API", async ({ page }) => {
  const response = await page.goto("/");
  expect(response?.status()).toBe(200);

  const hospital = await page.evaluate(async () => (await fetch("/api/patient/v1/tenant")).json());
  expect(Object.keys(hospital)).toContain("front_desk_hours");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(hospital.name);
  await expect(page).toHaveTitle(hospital.name);
});

test("an address without a hospital is a 404 that names none", async ({ page }) => {
  const response = await page.goto(`http://nobody.localhost:${APP_PORT}/`);
  expect(response?.status()).toBe(404);
  await expect(page.getByRole("heading", { level: 1, name: "We couldn't find a hospital at this address" })).toBeVisible();
});

test("while the API is down the page says so, with status 503", async ({ page }) => {
  const response = await page.goto(`http://${HOST}:${CUT_OFF_PORT}/`);
  expect(response?.status()).toBe(503);
  await expect(page.getByRole("heading", { level: 1, name: "This page isn't available right now" })).toBeVisible();
});
