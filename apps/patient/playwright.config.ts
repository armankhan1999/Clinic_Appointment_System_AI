import { defineConfig, devices } from "@playwright/test";
import { browserTests } from "@slotsense/config/playwright";

import { API_PORT, APP_PORT, CUT_OFF_PORT, HOST } from "./tests/e2e/stack";

/*
 * End-to-end tests against the standalone production build, the same server the container image runs. Run
 * `npm run build` first. With PATIENT_E2E_API_PORT and PATIENT_E2E_HOST they use a running API and its database;
 * without them, as in CI, tests/e2e/contract-api.mjs answers what that API answers.
 */
const shared = browserTests(!!process.env.CI);
const realApi = process.env.PATIENT_E2E_API_PORT !== undefined;

const app = (port: number, apiPort: number) => ({
  command: "npm run start",
  env: { PORT: String(port), HOSTNAME: "localhost", API_PORT: String(apiPort) },
  url: `http://localhost:${port}/favicon.ico`,
  reuseExistingServer: false,
  timeout: 60_000,
});

export default defineConfig({
  ...shared,
  fullyParallel: true,
  use: { ...shared.use, baseURL: `http://${HOST}:${APP_PORT}` },
  webServer: [
    ...(realApi
      ? []
      : [{ command: `node tests/e2e/contract-api.mjs ${API_PORT}`, url: `http://127.0.0.1:${API_PORT}/healthz`, reuseExistingServer: false }]),
    app(APP_PORT, API_PORT),
    app(CUT_OFF_PORT, 1), // nothing listens on port 1: the API is down
  ],
  projects: [
    { name: "phone", use: { ...devices["Pixel 5"], viewport: { width: 360, height: 740 } } },
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 800 } } },
  ],
});
