import { expect, test } from "./browser";
import { APP_PORT, CUT_OFF_PORT, HOST } from "./stack";

// P8-S01-AC2. Every other test also fails on a violation or on a request to another origin (browser.ts).
const PAGES = [
  ["a hospital's page", `http://${HOST}:${APP_PORT}/`],
  ["the page of a host without a hospital", `http://nobody.localhost:${APP_PORT}/`],
  ["the page while the API is down", `http://${HOST}:${CUT_OFF_PORT}/`],
];

for (const [what, url] of PAGES) {
  test(`${what} has a strict policy, its own nonce on every script, and is neither cached nor framed`, async ({ page }) => {
    const first = await page.goto(url);
    const headers = (await first?.allHeaders()) ?? {};
    const html = (await first?.text()) ?? "";
    const policy = headers["content-security-policy"];
    const nonce = /script-src 'self' 'nonce-([^']+)' 'strict-dynamic';/.exec(policy)?.[1];

    expect(nonce).toBeTruthy();
    expect(policy).not.toContain("unsafe-");
    expect(policy).toContain("frame-ancestors 'none'");
    expect(policy).toContain("report-uri /api/patient/v1/csp-reports; report-to csp");
    expect(headers["reporting-endpoints"]).toBe('csp="/api/patient/v1/csp-reports"');
    expect(headers["x-frame-options"]).toBe("DENY");
    expect(headers["x-content-type-options"]).toBe("nosniff");
    expect(headers["referrer-policy"]).toBe("no-referrer");
    expect(headers["permissions-policy"]).toContain("camera=()");
    expect(headers["cache-control"]).toContain("no-store");
    expect(headers["x-powered-by"]).toBeUndefined();
    expect(Object.keys(headers)).not.toContain("x-slotsense-site");

    const scripts = html.match(/<script\b[^>]*>/g) ?? [];
    expect(scripts.length).toBeGreaterThan(0);
    for (const script of scripts) expect(script).toContain(`nonce="${nonce}"`);

    const second = await page.reload();
    expect((await second?.allHeaders())?.["content-security-policy"]).not.toContain(nonce);
  });
}

test("a script that got into the page does not run, and the browser says it was blocked", async ({ page, cleanBrowser }) => {
  await page.route("**/", async (route) => {
    const response = await route.fetch();
    const body = (await response.text()).replace("</body>", "<script>window.injected = true</script></body>");
    await route.fulfill({ response, body });
  });
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

  expect(await page.evaluate(() => "injected" in window)).toBe(false);
  // The one test that wants a violation. It also shows that the listener behind every other test works.
  await expect.poll(() => cleanBrowser.problems).toContain("CSP script-src-elem blocked inline");
  cleanBrowser.problems.length = 0;
});

test("the report endpoint takes a browser's report on the page's own origin", async ({ page }) => {
  await page.goto("/");
  const status = await page.evaluate(async () => {
    const body = JSON.stringify({ "csp-report": { "document-uri": location.href, "violated-directive": "img-src" } });
    const headers = { "Content-Type": "application/csp-report" };
    return (await fetch("/api/patient/v1/csp-reports", { method: "POST", headers, body })).status;
  });
  expect(status).toBe(204);
});
