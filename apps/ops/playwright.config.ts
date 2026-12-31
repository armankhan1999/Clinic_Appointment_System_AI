import { defineConfig, devices } from "@playwright/test";
import { browserTests } from "@slotsense/config/playwright";

/*
 * End-to-end tests against the standalone production build, the same server the container image runs.
 * They need no backend: they cover the sign-in with the API's answers stubbed, what the console does before an
 * operator is signed in, and that it stays closed when the operations API does not confirm a session. Run
 * `npm run build` first.
 */
const port = Number(process.env.OPS_E2E_PORT ?? 3300);
const shared = browserTests(!!process.env.CI);

export default defineConfig({
  ...shared,
  fullyParallel: true,
  use: { ...shared.use, baseURL: `http://127.0.0.1:${port}` },
  webServer: {
    command: "npm run start",
    env: { PORT: String(port), HOSTNAME: "127.0.0.1" },
    url: `http://127.0.0.1:${port}/login`,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
  projects: [{ name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
});
