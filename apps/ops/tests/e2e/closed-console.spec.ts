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

  test("the sign-in page asks for a work email and a password, and checks them before sending", async ({ page }) => {
    const problems = watchConsole(page);
    let sent = 0;
    await page.route("**/api/ops/v1/auth/login", (route) => {
      sent += 1;
      return route.abort();
    });
    await page.goto("/login");

    await page.getByRole("button", { name: "Email me a code" }).click();
    await expect(page.getByText("Enter your work email")).toBeVisible();
    await expect(page.getByLabel("Work email")).toBeFocused();
    await expect(page.getByLabel("Password", { exact: true })).toHaveAttribute("autocomplete", "current-password");
    expect(sent).toBe(0);
    expect(problems).toEqual([]);
  });
});

// P3-S08-T03: the API's answers stand in for it; the API's own tests cover the database side.
test.describe("signing in", () => {
  const session = {
    operator: { id: "0190a1b2-0000-7000-8000-000000000001", email: "asha@slotsense.test", display_name: "Asha Rao", role: "support" },
    csrf_token: "csrf-1",
    expires_at: "2027-01-01T08:00:00Z",
    mfa_at: "2027-01-01T00:00:00Z",
    idle_timeout_seconds: 900,
    active_grants: [],
  };

  test("a password and the code from the email open the console", async ({ page, context, baseURL }) => {
    const problems = watchConsole(page);
    const bodies: unknown[] = [];
    await page.route("**/api/ops/v1/auth/login", async (route) => {
      bodies.push(route.request().postDataJSON());
      await route.fulfill({ json: { attempt_id: "attempt-1", expires_in_seconds: 600, resend_in_seconds: 30 } });
    });
    await page.route("**/api/ops/v1/auth/login/verify", async (route) => {
      bodies.push(route.request().postDataJSON());
      // The API sets the session cookie with its answer; the browser keeps it as the forged one below.
      await addForgedSession(context, baseURL);
      await route.fulfill({ json: session });
    });
    await page.route("**/api/ops/v1/auth/me", (route) => route.fulfill({ json: session }));
    await page.goto("/login");

    await page.getByLabel("Work email").fill("asha@slotsense.test");
    await page.getByLabel("Password", { exact: true }).fill("a long operator password");
    await page.getByRole("button", { name: "Email me a code" }).click();
    await expect(page.getByText("We sent a code to")).toBeVisible();
    await expect(page.getByRole("button", { name: /New code in \d+ s/ })).toBeDisabled();

    await page.getByLabel("Code from the email").fill("123456");
    await page.getByRole("button", { name: "Sign in" }).click();

    await expect(page).toHaveURL("/");
    await expect(page.getByRole("heading", { level: 1, name: "No operations screens in this release" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
    expect(bodies).toEqual([
      { email: "asha@slotsense.test", password: "a long operator password" },
      { attempt_id: "attempt-1", code: "123456" },
    ]);
    expect(problems).toEqual([]);
  });

  test("a locked sign-in says when to try again", async ({ page }) => {
    const lockedUntil = new Date(Date.now() + 14 * 60_000).toISOString();
    await page.route("**/api/ops/v1/auth/login", (route) =>
      route.fulfill({
        status: 423,
        json: { type: "about:blank", title: "Locked", status: 423, code: "ACCOUNT_LOCKED", locked_until: lockedUntil },
      }),
    );
    await page.goto("/login");
    await page.getByLabel("Work email").fill("asha@slotsense.test");
    await page.getByLabel("Password", { exact: true }).fill("a wrong password");
    await page.getByRole("button", { name: "Email me a code" }).click();

    const alert = page.getByRole("region", { name: "Sign in with your operator account" }).getByRole("alert");
    await expect(alert).toContainText("Sign-in is locked for now");
    await expect(alert).toContainText("about 14 minutes");
    await expect(page.getByLabel("Password", { exact: true })).toHaveValue("");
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
    // These tests run without the operations API, so its documented answer stands in for it here.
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
