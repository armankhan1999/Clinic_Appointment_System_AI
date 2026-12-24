// @vitest-environment node
import { describe, expect, it } from "vitest";

import { LOCALES } from "@slotsense/i18n/locales";
import { messagesFor, problemMessage } from "@slotsense/i18n/messages";

/** Every text of a catalogue by its path, for example "patient.home.call". */
function texts(value: object, path = ""): Map<string, string> {
  return new Map(
    Object.entries(value).flatMap(([key, each]): [string, string][] =>
      typeof each === "string" ? [[`${path}${key}`, each]] : [...texts(each, `${path}${key}.`)],
    ),
  );
}

const english = texts(messagesFor("en"));

describe.each(LOCALES)("the %s catalogue", (locale) => {
  const catalogue = texts(messagesFor(locale));

  it("has every text, and none that English does not have", () => {
    expect([...catalogue.keys()]).toEqual([...english.keys()]);
  });

  it("has no empty text and no stray space", () => {
    for (const [key, text] of catalogue) {
      expect(text, key).not.toBe("");
      expect(text, key).toBe(text.trim());
    }
  });

  it("calls the product SlotSense AI only", () => {
    for (const [key, text] of catalogue) if (/slotsense/i.test(text)) expect(text, key).toContain("SlotSense AI");
  });
});

/**
 * The part of a Hindi text that must be in Devanagari: the product name and `{placeholder}` tokens, which the code
 * fills with names, dates and references, are set aside (the owner's decision, 24 Dec 2026).
 */
function translatable(text: string): string {
  return text.replace("SlotSense AI", "").replace(/\{\w+\}/g, "");
}

// P8-S01-AC4: all text changes, so nothing may be left in English.
it("has every Hindi text in Devanagari", () => {
  for (const [key, text] of texts(messagesFor("hi"))) {
    const rest = translatable(text);
    expect(rest, key).toMatch(/\p{Script=Devanagari}/u);
    expect(rest, key).not.toMatch(/[A-Za-z]/);
  }
});

it("sets aside placeholders only: a Latin word outside braces still counts as English", () => {
  expect(translatable("{name} की {when} को विज़िट है")).not.toMatch(/[A-Za-z]/);
  expect(translatable("{name} की visit है")).toMatch(/[A-Za-z]/);
  expect(translatable("{name } की विज़िट है"), "not a placeholder").toMatch(/[A-Za-z]/);
});

describe("problemMessage", () => {
  // The codes of LLD 12.13 a patient can meet, and those the patient API answers with today (shared/errors.py).
  // Left out: PLAN_LIMIT_REACHED (staff only), ORIGIN_NOT_ALLOWED (nothing is shown) and TENANT_SUSPENDED (a patient
  // gets NOT_FOUND, P8-S02-AC3).
  const CODES = [
    "VALIDATION_ERROR", "UNAUTHENTICATED", "STEP_UP_REQUIRED", "FORBIDDEN", "FEATURE_NOT_IN_PLAN", "NOT_FOUND", "SLOT_TAKEN",
    "SLOT_UNAVAILABLE", "HOLD_EXPIRED", "PRECONDITION_FAILED", "IDEMPOTENCY_CONFLICT", "OTP_INVALID", "OTP_EXPIRED",
    "OTP_LOCKED", "HIS_UNAVAILABLE", "QUOTA_EXCEEDED", "RATE_LIMITED", "TIMEOUT", "NETWORK_ERROR", "PAYLOAD_TOO_LARGE",
    "UNSUPPORTED_MEDIA_TYPE", "SERVICE_UNAVAILABLE", "INTERNAL",
  ];

  it.each(CODES)("has its own text for %s in every language", (code) => {
    for (const locale of LOCALES) {
      const messages = messagesFor(locale);
      expect(problemMessage(messages, code)).not.toBe(messages.problems.UNKNOWN);
    }
  });

  it.each(["TENANT_CONTEXT_MISSING", "", "toString", "__proto__"])("has one general text for %j", (code) => {
    expect(problemMessage(messagesFor("hi"), code)).toBe("कुछ गड़बड़ हो गई। कुछ मिनट बाद फिर कोशिश करें।");
  });
});
