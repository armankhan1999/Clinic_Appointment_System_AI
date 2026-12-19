// @vitest-environment node
import { globSync } from "node:fs";

import { expect, it } from "vitest";

import { MISSING_PAGE, NO_HOSPITAL_PAGE, PAGES } from "@/lib/pages";

it("lists every page there is, so that none of them answers 404", () => {
  const folders = globSync("**/page.tsx", { cwd: new URL("../../app/[lang]/", import.meta.url) });
  const addresses = folders.map((file) => {
    const segments = file.split(/[\\/]/).slice(0, -1);
    return `/${segments.filter((segment) => !segment.startsWith("(")).join("/")}`;
  });
  expect(addresses.sort()).toEqual([...PAGES, MISSING_PAGE, NO_HOSPITAL_PAGE].sort());
});
