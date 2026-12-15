import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";

/**
 * Unit and component tests of one app or package: jsdom, files in tests/unit (apps) or tests (packages),
 * "@" for the app's own root.
 *
 * @param {string} configUrl `import.meta.url` of the calling vitest.config.mts
 * @param {NonNullable<import("vitest/config").ViteUserConfig["test"]>} [test] settings that differ from the preset
 */
export function unitTests(configUrl, test = {}) {
  return defineConfig({
    resolve: {
      alias: { "@": fileURLToPath(new URL("./", configUrl)) },
    },
    oxc: {
      jsx: { runtime: "automatic" },
    },
    test: {
      environment: "jsdom",
      include: ["tests/**/*.test.{ts,tsx}"],
      restoreMocks: true,
      unstubGlobals: true,
      ...test,
    },
  });
}
