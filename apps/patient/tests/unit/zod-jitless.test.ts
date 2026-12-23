import { expect, test } from "vitest";

test("the browser's first script turns off Zod's eval-compiled parsers before any schema is built", async () => {
  await import("../../instrumentation-client");
  const { z } = await import("zod");
  expect(z.config().jitless).toBe(true);
});
