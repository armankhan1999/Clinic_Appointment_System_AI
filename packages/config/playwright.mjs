/**
 * Playwright settings every app's end-to-end suite shares. Spread `use` when the app adds to it.
 *
 * @param {boolean} ci
 * @returns {import("@playwright/test").PlaywrightTestConfig}
 */
export function browserTests(ci) {
  return {
    testDir: "./tests/e2e",
    forbidOnly: ci,
    reporter: [["list"], ["html", { open: "never" }]],
    use: { trace: "retain-on-failure", screenshot: "only-on-failure" },
  };
}
