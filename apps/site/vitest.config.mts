import { unitTests } from "@slotsense/config/vitest";

export default unitTests(import.meta.url, {
  include: ["tests/unit/**/*.test.{ts,tsx}"],
  setupFiles: ["tests/unit/setup.ts"],
  unstubEnvs: true,
});
