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
  await expect(page).toHaveTitle("We couldn't find a hospital at this address | SlotSense AI");
});

test("while the API is down the page says so, with status 503", async ({ page }) => {
  const response = await page.goto(`http://${HOST}:${CUT_OFF_PORT}/`);
  expect(response?.status()).toBe(503);
  await expect(page.getByRole("heading", { level: 1, name: "This page isn't available right now" })).toBeVisible();
  await expect(page).toHaveTitle("This page isn't available right now | SlotSense AI");

  const again = page.waitForResponse((each) => each.url() === page.url());
  await page.getByRole("link", { name: "Try again" }).click();
  expect((await again).status()).toBe(503);
});

// On a slow connection the text must not wait for the scripts, and some browsers never run them.
test.describe("without JavaScript", () => {
  test.use({ javaScriptEnabled: false });

  for (const [what, path, heading] of [
    ["the home page", "/en", /./],
    ["a missing page", "/en/no/such/page", /^This page doesn't exist$/],
  ] as const) {
    test(`${what} shows its text, and the language switch leads to the same page`, async ({ page }) => {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
      await page.getByRole("link", { name: "हिन्दी" }).click();
      await expect(page).toHaveURL(path.replace("/en", "/hi"));
      await expect(page.locator("html")).toHaveAttribute("lang", "hi");
    });
  }
});
