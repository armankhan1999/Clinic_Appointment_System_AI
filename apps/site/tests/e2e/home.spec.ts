import { expect, test, type Page } from "@playwright/test";

const CHAPTER_IDS = ["dawn", "queue", "booking", "changes", "reminders", "handoff", "desk", "platform", "night"];

/** Collects console errors/warnings and page errors for the whole test. */
function watchConsole(page: Page) {
  const problems: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error" || message.type() === "warning") problems.push(`${message.type()}: ${message.text()}`);
  });
  page.on("pageerror", (error) => problems.push(`pageerror: ${error.message}`));
  return problems;
}

async function scrollThroughStory(page: Page) {
  const height = await page.evaluate(() => document.documentElement.scrollHeight);
  for (let y = 0; y <= height; y += 600) {
    await page.evaluate((top) => window.scrollTo({ top, behavior: "instant" }), y);
    await page.waitForTimeout(80);
  }
}

test("serves the homepage with strict security headers and no third-party requests", async ({ page, baseURL }) => {
  const origins = new Set<string>();
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.protocol.startsWith("http")) origins.add(url.origin);
  });
  const response = await page.goto("/");
  expect(response?.status()).toBe(200);
  const headers = response?.headers() ?? {};
  expect(headers["content-security-policy"]).toContain("default-src 'self'");
  expect(headers["content-security-policy"]).toContain("frame-ancestors 'none'");
  expect(headers["content-security-policy"]).toContain("font-src 'self'");
  expect(headers["x-content-type-options"]).toBe("nosniff");
  expect(headers["x-frame-options"]).toBe("DENY");
  expect(headers["x-powered-by"]).toBeUndefined();

  await scrollThroughStory(page);
  expect([...origins]).toEqual([new URL(baseURL!).origin]);
});

test("tells the whole day, chapter by chapter, without console errors", async ({ page }) => {
  const problems = watchConsole(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "The front desk that never closes." })).toBeVisible();
  const ids = await page.locator("section[data-chapter]").evaluateAll((sections) => sections.map((s) => s.id));
  expect(ids).toEqual(CHAPTER_IDS);

  await scrollThroughStory(page);
  await expect(page.getByRole("heading", { name: "Lights down. Booking stays on." })).toBeVisible();
  await expect(page.locator("footer")).toBeVisible();
  expect(problems).toEqual([]);
});

test("never scrolls sideways", async ({ page }) => {
  await page.goto("/");
  await scrollThroughStory(page);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test("J and K move between chapters and focus the chapter", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === "phone", "Keyboard shortcuts are a desktop feature");
  await page.goto("/");
  await page.waitForLoadState("networkidle");

  await page.keyboard.press("j");
  await expect(page.locator("#queue")).toBeFocused();
  await expect(page.locator('[data-rail-link][aria-current="step"]')).toHaveAttribute("href", "#queue", { timeout: 5_000 });

  await page.keyboard.press("j");
  await expect(page.locator("#booking")).toBeFocused();

  await page.keyboard.press("k");
  await expect(page.locator("#queue")).toBeFocused();

  // Modifier shortcuts belong to the browser and assistive technology.
  await page.keyboard.press("Control+j");
  await expect(page.locator("#queue")).toBeFocused();
});

test.describe("with reduced motion", () => {
  test.use({ reducedMotion: "reduce" });

  test("shows every scene in its final state, with no smooth scrolling or pinning", async ({ page }) => {
    const problems = watchConsole(page);
    await page.goto("/");
    await page.waitForLoadState("networkidle");
    expect(await page.evaluate(() => document.documentElement.classList.contains("lenis"))).toBe(false);
    expect(await page.locator(".pin-spacer").count()).toBe(0);

    const notShown = await page
      .locator("[data-reveal], [data-chat-line], [data-slot-fill], [data-reminder], [data-attention-item], .hero-fade, .hero-word > span")
      .evaluateAll((elements) =>
        elements.filter((e) => {
          const style = getComputedStyle(e);
          return Number(style.opacity) < 1 || style.visibility === "hidden";
        }).length,
      );
    expect(notShown).toBe(0);
    expect(problems).toEqual([]);
  });
});

test("links staff to the dashboard sign-in and demo requests to email", async ({ page }) => {
  await page.goto("/");
  const signIn = page.getByRole("link", { name: "Staff sign in" }).first();
  await expect(signIn).toHaveAttribute("href", /^https?:\/\/[^/]+\/login$/);
  const demo = page.getByRole("link", { name: /Book a demo/ }).first();
  await expect(demo).toHaveAttribute("href", /^mailto:[^?]+\?subject=SlotSense%20AI%20demo$/);
});
