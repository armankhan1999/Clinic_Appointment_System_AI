import { expect, test, type BrowserContext, type Page } from "@playwright/test";

const CONSOLE_PAGES = ["/", "/tenants", "/access-grants?status=open", "/no-such-page"];

/** Collects everything the browser complains about, including scripts and styles the policy blocked. */
function watchConsole(page: Page): string[] {
  const problems: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error" || message.type() === "warning") problems.push(message.text());
  });
  page.on("pageerror", (error) => problems.push(String(error)));
  return problems;
}

/** A cookie nobody issued: what an attacker, or an operator whose session expired, would send. */
async function addForgedSession(context: BrowserContext, baseURL: string | undefined) {
  await context.addCookies([
    { name: "__Host-ops_session", value: "forged", url: baseURL?.replace("http:", "https:") ?? "", secure: true, httpOnly: true },
  ]);
}

// P3-S08-AC1
test.describe("without a session", () => {
  for (const path of CONSOLE_PAGES) {
    test(`${path} leads to the sign-in page`, async ({ page }) => {
      const problems = watchConsole(page);
      await page.goto(path);

      await expect(page).toHaveURL(path === "/" ? "/login" : `/login?next=${encodeURIComponent(path)}`);
      await expect(page.getByRole("heading", { level: 1, name: "Operator sign-in" })).toBeVisible();
      expect(problems).toEqual([]);
    });
  }

  test("the redirect itself carries no page content", async ({ request }) => {
    const response = await request.get("/tenants", { maxRedirects: 0 });
    expect(response.status()).toBe(307);
    expect(await response.text()).not.toContain("<html");
  });

  test("the sign-in page offers no form or button that cannot work yet", async ({ page }) => {
    await page.goto("/login");
    await expect(page.getByText("Sign-in isn't available in this release")).toBeVisible();
    expect(await page.locator("form, input, button").count()).toBe(0);
  });
});

test.describe("with a cookie the API does not confirm", () => {
  test("the console stays closed and says why", async ({ page, context, baseURL }) => {
    await addForgedSession(context, baseURL);
    await page.goto("/");

    await expect(page.getByRole("heading", { name: "We couldn't confirm your session" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign out" })).toHaveCount(0);
    await expect(page.getByText("No operations screens in this release")).toHaveCount(0);
  });

  test("a 401 from the API leads to the sign-in page, without a redirect loop", async ({ page, context, baseURL }) => {
    await addForgedSession(context, baseURL);
    // The operations API does not exist yet (P3-S08-T03), so its documented answer stands in for it here.
    await page.route("**/api/ops/v1/auth/me", (route) =>
      route.fulfill({ status: 401, json: { error: { code: "UNAUTHENTICATED", message: "The session has ended." } } }),
    );
    await page.goto("/");

    await expect(page).toHaveURL("/login");
    await expect(page.getByRole("heading", { level: 1, name: "Operator sign-in" })).toBeVisible();
  });
});

test.describe("response headers", () => {
  test("each page has a strict policy with its own nonce, and is neither cached, framed nor indexed", async ({ request }) => {
    const first = await request.get("/login");
    const second = await request.get("/login");
    const headers = first.headers();
    const policy = headers["content-security-policy"];
    const nonce = /script-src 'self' 'nonce-([^']+)' 'strict-dynamic';/.exec(policy)?.[1];

    expect(nonce).toBeTruthy();
    expect(second.headers()["content-security-policy"]).not.toContain(nonce);
    expect(policy).not.toContain("unsafe-");
    expect(policy).toContain("frame-ancestors 'none'");
    expect(headers["x-frame-options"]).toBe("DENY");
    expect(headers["x-content-type-options"]).toBe("nosniff");
    expect(headers["referrer-policy"]).toBe("no-referrer");
    expect(headers["permissions-policy"]).toContain("camera=()");
    expect(headers["x-robots-tag"]).toBe("noindex, nofollow");
    expect(headers["cache-control"]).toContain("no-store");
    expect(headers["x-powered-by"]).toBeUndefined();

    const html = await first.text();
    const scripts = html.match(/<script\b[^>]*>/g) ?? [];
    expect(scripts.length).toBeGreaterThan(0);
    for (const script of scripts) expect(script).toContain(`nonce="${nonce}"`);
  });

  test("an injected inline script does not run", async ({ page }) => {
    await page.route("**/login", async (route) => {
      const response = await route.fetch();
      const body = (await response.text()).replace("</body>", "<script>window.injected = true</script></body>");
      await route.fulfill({ response, body });
    });
    await page.goto("/login");

    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    expect(await page.evaluate(() => "injected" in window)).toBe(false);
  });
});

test.describe("layout", () => {
  for (const width of [375, 768, 1440]) {
    test(`the sign-in page fits a ${width} px wide screen`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/login");
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow).toBeLessThanOrEqual(0);
      await expect(page.getByRole("heading", { level: 2 })).toBeInViewport();
    });
  }
});
