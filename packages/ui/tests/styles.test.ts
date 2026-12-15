// @vitest-environment node
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { compile } from "tailwindcss";
import { describe, expect, it } from "vitest";

const source = fileURLToPath(new URL("../src", import.meta.url));
const tailwind = createRequire(import.meta.url).resolve("tailwindcss/index.css");

const compiled = compile(readFileSync(new URL("../src/styles.css", import.meta.url), "utf8"), {
  base: source,
  // tw-animate-css only adds animation utilities, which these tests do not look at.
  loadStylesheet: async (id) => ({
    path: tailwind,
    base: path.dirname(tailwind),
    content: id === "tailwindcss" ? readFileSync(tailwind, "utf8") : "",
  }),
});

// Every app gets these styles with one import, so a mistake here would unstyle all of them without any error.
describe("styles.css", () => {
  it("tells Tailwind to scan the primitives, which it would otherwise skip as part of node_modules", async () => {
    const folders = (await compiled).sources.map(({ base, pattern }) => path.resolve(base, pattern));
    expect(folders).toContain(source);
  });

  it("turns the tokens into utilities and keeps the custom variants the primitives use", async () => {
    const css = (await compiled).build(["bg-sidebar", "text-body-sm", "animate-page-in", "data-open:bg-muted"]);
    expect(css).toContain("background-color: var(--sidebar)");
    expect(css).toContain("font-size: 0.9375rem");
    expect(css).toContain("page-in 240ms");
    expect(css).toContain('[data-state="open"]');
  });
});
