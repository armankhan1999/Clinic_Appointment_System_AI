import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";

import { expect, test } from "./browser";
import { APP_PORT, CUT_OFF_PORT, HOST } from "./stack";

// The automated part of P8-S01-AC5. Screen reader checks are done by hand.
const PAGES = [
  ["the home page", `http://${HOST}:${APP_PORT}`, ""],
  ["a missing page", `http://${HOST}:${APP_PORT}`, "/no/such/page"],
  ["a host without a hospital", `http://nobody.localhost:${APP_PORT}`, ""],
  ["the page while the API is down", `http://${HOST}:${CUT_OFF_PORT}`, ""],
] as const;

/** Links and buttons smaller than 44 by 44 pixels, the size the design system asks for. */
const smallTargets = (page: Page) =>
  page.locator("a:visible, button:visible").evaluateAll((targets) =>
    targets
      .map((target) => ({ text: target.textContent, box: target.getBoundingClientRect() }))
      .filter(({ box }) => box.width > 1 && (box.width < 44 || box.height < 44))
      .map(({ text, box }) => `${text} ${box.width} x ${box.height}`),
  );

for (const [what, origin, path] of PAGES) {
  for (const language of ["en", "hi"]) {
    test(`${what} has no serious or critical finding, clear landmarks and large targets (${language})`, async ({ page }) => {
      await page.goto(`${origin}/${language}${path}`);

      const { violations } = await new AxeBuilder({ page }).analyze();
      const grave = violations.filter(({ impact }) => impact === "serious" || impact === "critical");
      expect(grave.map(({ id, nodes }) => `${id}: ${nodes.map(({ html }) => html).join(" ")}`)).toEqual([]);

      for (const landmark of ["banner", "navigation", "main", "contentinfo"] as const) {
        await expect(page.getByRole(landmark)).toHaveCount(1);
      }
      await expect(page.getByRole("main").getByRole("heading", { level: 1 })).toHaveCount(1);
      const levels = await page.locator("h1, h2, h3, h4").evaluateAll((all) => all.map(({ tagName }) => Number(tagName[1])));
      expect(levels.every((level, index) => level <= (levels[index - 1] ?? 0) + 1)).toBe(true);
      expect(await smallTargets(page)).toEqual([]);
    });
  }
}

test("the keyboard reaches everything in order, starting with a link past the header", async ({ page }) => {
  await page.goto("/en");
  const focused = () => page.evaluate(() => document.activeElement?.textContent);

  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to the main content" });
  await expect(skip).toBeFocused();
  await expect(skip).toBeInViewport();
  await page.keyboard.press("Tab");
  expect(await focused()).toBe("English");
  const outline = await page.evaluate(() => getComputedStyle(document.activeElement ?? document.body).outlineStyle);
  expect(outline).not.toBe("none");
  await page.keyboard.press("Tab");
  expect(await focused()).toBe("हिन्दी");

  await skip.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("main")).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("main").getByRole("link")).toBeFocused();
});

for (const [what, origin, path] of PAGES) {
  test(`${what} never scrolls sideways on a 320 pixel wide screen or with text twice as large`, async ({ page }) => {
    const overflow = () => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    for (const language of ["en", "hi"]) {
      await page.setViewportSize({ width: 320, height: 640 });
      await page.goto(`${origin}/${language}${path}`);
      expect(await overflow()).toBe(0);
      await page.setViewportSize({ width: 360, height: 740 });
      await page.evaluate(() => (document.documentElement.style.fontSize = "200%"));
      expect(await overflow()).toBe(0);
    }
  });
}
