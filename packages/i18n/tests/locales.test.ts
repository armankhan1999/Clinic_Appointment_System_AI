// @vitest-environment node
import { describe, expect, it } from "vitest";

import { chooseLocale, localePath, splitLocale, toLocale, type LanguageHints } from "@slotsense/i18n/locales";

describe("toLocale", () => {
  it.each([["hi", "hi"], ["hi-IN", "hi"], ["EN-us", "en"], [" en", "en"]])("reads %j as %s", (tag, locale) => {
    expect(toLocale(tag)).toBe(locale);
  });

  it.each(["ta", "ta-IN", "hindi", "", "*", null, undefined])("has no catalogue for %j", (tag) => {
    expect(toLocale(tag)).toBeNull();
  });
});

describe("the language in a path", () => {
  it.each([
    ["/", null, "/"],
    ["/hi", "hi", "/"],
    ["/hi/", "hi", "/"],
    ["/en/d/AbC123", "en", "/d/AbC123"],
    ["/d/hi", null, "/d/hi"],
    ["/hindi", null, "/hindi"],
    ["/ta/book", null, "/ta/book"],
    ["/HI", null, "/HI"],
  ])("splits %s", (pathname, locale, path) => {
    expect(splitLocale(pathname)).toEqual({ locale, path });
  });

  it("is put back in front", () => {
    expect([localePath("hi", "/"), localePath("en", "/d/AbC123")]).toEqual(["/hi", "/en/d/AbC123"]);
  });
});

// Frontend LLD 12.14: path, cookie, the hospital's default, the browser's languages.
describe("chooseLocale", () => {
  const all: LanguageHints = { path: "en", cookie: "hi", tenantDefault: "en", acceptLanguage: "hi" };

  it("takes the first hint that is there", () => {
    expect(chooseLocale(all)).toBe("en");
    expect(chooseLocale({ ...all, path: null })).toBe("hi");
    expect(chooseLocale({ ...all, path: null, cookie: undefined })).toBe("en");
    expect(chooseLocale({ ...all, path: null, cookie: undefined, tenantDefault: undefined })).toBe("hi");
    expect(chooseLocale({ path: null, cookie: undefined, tenantDefault: undefined, acceptLanguage: null })).toBe("en");
  });

  it("passes over a language without a catalogue", () => {
    expect(chooseLocale({ path: null, cookie: "xx", tenantDefault: "ta-IN", acceptLanguage: "hi-IN" })).toBe("hi");
  });

  it.each([
    ["hi-IN,hi;q=0.9,en;q=0.8", "hi"],
    ["en;q=0.5, hi;q=0.9", "hi"],
    ["ta-IN, ta;q=0.9, hi;q=0.4", "hi"],
    ["hi;q=0, en;q=0.1", "en"],
    ["hi;q=nonsense", "en"],
    ["*", "en"],
    [";;,,=", "en"],
  ])("reads Accept-Language %j as %s", (acceptLanguage, locale) => {
    expect(chooseLocale({ path: null, cookie: undefined, tenantDefault: undefined, acceptLanguage })).toBe(locale);
  });
});
