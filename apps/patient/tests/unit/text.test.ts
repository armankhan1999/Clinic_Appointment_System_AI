// @vitest-environment node
import { expect, it } from "vitest";

import { languageOf, telephoneUri } from "@/lib/text";

it.each([
  ["Demo Family Clinic", "en"],
  ["Mon to Sat, 9:00 AM to 6:00 PM", "en"],
  ["सनराइज़ अस्पताल", "hi"],
  ["Sunrise सनराइज़", "hi"],
  ["சூரியோதயம் மருத்துவமனை", undefined],
])("reads the language of %j as %s", (text, language) => {
  expect(languageOf(text)).toBe(language);
});

it.each([
  ["+91 22 5550 0100", "tel:+912255500100"],
  ["(022) 5550-0100", "tel:02255500100"],
  ["108", "tel:108"],
])("can dial %j", (phone, uri) => {
  expect(telephoneUri(phone)).toBe(uri);
});

it.each(["022 5550 0100 / 0200", "5550 0100 ext 12", "ask at the desk", "", "12", "javascript:alert(1)", "+91+22"])(
  "does not guess how to dial %j",
  (phone) => {
    expect(telephoneUri(phone)).toBeNull();
  },
);
