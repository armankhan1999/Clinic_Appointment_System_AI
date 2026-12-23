// @vitest-environment node
import { globSync } from "node:fs";

import { expect, it } from "vitest";

import { isPage, MISSING_PAGE, NO_HOSPITAL_PAGE, PAGE_PATTERNS, PAGES } from "@/lib/pages";

it("lists every page there is, so that none of them answers 404", () => {
  const folders = globSync("**/page.tsx", { cwd: new URL("../../app/[lang]/", import.meta.url) });
  const addresses = folders.map((file) => {
    const segments = file.split(/[\\/]/).slice(0, -1);
    return `/${segments.filter((segment) => !segment.startsWith("(")).join("/")}`;
  });
  expect(addresses.sort()).toEqual([...PAGES, ...PAGE_PATTERNS.keys(), MISSING_PAGE, NO_HOSPITAL_PAGE].sort());
});

it("answers a doctor's address only in the shape of a slug", () => {
  expect(isPage("/doctors/dr-kavya-rao")).toBe(true);
  for (const path of ["/doctors/", "/doctors/Dr-Rao", "/doctors/dr-rao/more", "/doctors/..", "/doctors/a"]) expect(isPage(path), path).toBe(false);
});
