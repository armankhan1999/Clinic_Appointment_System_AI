import { defineConfig, devices } from "@playwright/test";
import { browserTests } from "@slotsense/config/playwright";

/*
 * End-to-end tests against the production build of the product site. The site has no backend, so the
 * suite is self-contained: `npm run build`, then `npm run test:e2e` (Playwright starts `next start`).
 */
const port = Number(process.env.SITE_E2E_PORT ?? 3200);

const shared = browserTests(!!process.env.CI);

export default defineConfig({
  ...shared,
  fullyParallel: true,
  retries: process.env.CI ? 1 : 0,
  use: {
    ...shared.use,
    baseURL: `http://localhost:${port}`,
  },
  webServer: {
    command: `npm run start -- --port ${port}`,
    url: `http://localhost:${port}`,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } },
    { name: "phone", use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, hasTouch: true } },
  ],
});
