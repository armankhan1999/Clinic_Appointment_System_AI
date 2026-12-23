import AxeBuilder from "@axe-core/playwright";

import { expect, test } from "./browser";

// E09-S03-AC1, AC3, AC4, AC5 against the contract API (or a running API with PATIENT_E2E_API_PORT): 50 doctors.
test("the directory states its order, shows each card's facts and pages by cursor 20 at a time", async ({ page }) => {
  await page.goto("/en/doctors");
  await expect(page.getByRole("heading", { level: 1, name: "Find a doctor" })).toBeVisible();
  await expect(page.getByText("No doctor can pay to be shown higher.")).toBeVisible();

  const cards = page.getByRole("article");
  await expect(cards).toHaveCount(20);
  const first = cards.first();
  for (const label of ["Earliest free time", "Fee for a first visit", "Qualifications", "Registration number", "Speaks"]) {
    await expect(first.getByText(label, { exact: true })).toBeVisible();
  }
  await expect(first.getByText("Registration checked by the hospital")).toBeVisible();

  await page.getByRole("link", { name: "More doctors" }).click();
  await expect(cards).toHaveCount(20);
  await page.getByRole("link", { name: "More doctors" }).click();
  await expect(cards).toHaveCount(10);
  await expect(page.getByRole("link", { name: "More doctors" })).toHaveCount(0);
  await page.getByRole("link", { name: "Back to the first page" }).click();
  await expect(cards).toHaveCount(20);
});

test("a search nobody matches suggests removing a filter and talking to staff (AC3)", async ({ page }) => {
  await page.goto("/en/doctors");
  await page.getByLabel("Specialty").fill("dermatology");
  await page.getByRole("button", { name: "Show doctors" }).click();
  await expect(page.getByRole("heading", { name: "No doctor matches this search" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Remove all filters" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Talk to staff" })).toHaveAttribute("href", /^tel:/);
});

test("a profile shows the approved bio with its AI label, and an unknown doctor says so", async ({ page }) => {
  await page.goto("/en/doctors");
  await page.getByRole("link", { name: "View profile" }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Dr. Test 01" })).toBeVisible();
  await expect(page.getByText("Written with AI help and approved by the hospital")).toBeVisible();

  await page.goto("/en/doctors/dr-nobody-here");
  await expect(page.getByRole("heading", { level: 1, name: "This doctor's page isn't available" })).toBeVisible();
});

for (const language of ["en", "hi"]) {
  test(`the directory and a profile have no serious axe finding and work by keyboard (${language}, AC5)`, async ({ page }) => {
    for (const path of ["/doctors", "/doctors/dr-test-01"]) {
      await page.goto(`/${language}${path}`);
      await expect(page.locator("html")).toHaveAttribute("lang", language);
      const { violations } = await new AxeBuilder({ page }).analyze();
      const grave = violations.filter(({ impact }) => impact === "serious" || impact === "critical");
      expect(grave.map(({ id, nodes }) => `${id}: ${nodes.map(({ html }) => html).join(" ")}`)).toEqual([]);
    }

    await page.goto(`/${language}/doctors`);
    await page.locator("#q").focus();
    for (const next of ["#branch", "#city", "#language", "#within_days"]) {
      await page.keyboard.press("Tab");
      await expect(page.locator(next)).toBeFocused();
    }
  });
}
