import { describe, expect, it } from "vitest";

import { CHAPTERS, chapterKeyDirection, chapterStep, clockBetween, clockForChapter, nextSky } from "@/lib/story";

function key(overrides: Partial<Parameters<typeof chapterKeyDirection>[0]> = {}) {
  return {
    key: "j",
    altKey: false,
    ctrlKey: false,
    metaKey: false,
    shiftKey: false,
    defaultPrevented: false,
    target: document.body,
    ...overrides,
  };
}

describe("chapters", () => {
  it("run through the day in order, from 07:00 to 21:00, with unique ids", () => {
    const times = CHAPTERS.map((c) => c.time);
    expect(times[0]).toBe("07:00");
    expect(times.at(-1)).toBe("21:00");
    expect([...times].sort()).toEqual(times);
    expect(new Set(CHAPTERS.map((c) => c.id)).size).toBe(CHAPTERS.length);
  });

  it("switch from light to dark once and never back", () => {
    const firstDark = CHAPTERS.findIndex((c) => c.tone === "dark");
    expect(firstDark).toBeGreaterThan(0);
    expect(CHAPTERS.slice(firstDark).every((c) => c.tone === "dark")).toBe(true);
  });

  it("blend each seam into the next chapter's sky, and the last into itself", () => {
    expect(nextSky("dawn")).toBe("--sky-morning");
    expect(nextSky("night")).toBe("--sky-night");
  });
});

describe("clockBetween", () => {
  it("interpolates between two times and rounds down to 5 minutes", () => {
    expect(clockBetween("07:00", "08:00", 0)).toBe("07:00");
    expect(clockBetween("07:00", "08:00", 0.5)).toBe("07:30");
    expect(clockBetween("07:00", "08:00", 0.49)).toBe("07:25");
    expect(clockBetween("09:30", "11:00", 1)).toBe("11:00");
  });

  it("clamps progress outside 0..1 and treats NaN as the start", () => {
    expect(clockBetween("13:00", "15:00", -0.4)).toBe("13:00");
    expect(clockBetween("13:00", "15:00", 7)).toBe("15:00");
    expect(clockBetween("13:00", "15:00", Number.NaN)).toBe("13:00");
  });

  it("rejects malformed times", () => {
    expect(() => clockBetween("7:00", "08:00", 0)).toThrow(/HH:MM/);
  });
});

describe("clockForChapter", () => {
  it("runs to the next chapter's time and stops at the last chapter", () => {
    expect(clockForChapter(0, 1)).toBe(CHAPTERS[1].time);
    expect(clockForChapter(CHAPTERS.length - 1, 0.8)).toBe("21:00");
    expect(() => clockForChapter(CHAPTERS.length, 0)).toThrow();
  });
});

describe("chapterStep", () => {
  it("moves one chapter and stops at both ends", () => {
    expect(chapterStep(0, 1)).toBe(1);
    expect(chapterStep(0, -1)).toBe(0);
    expect(chapterStep(CHAPTERS.length - 1, 1)).toBe(CHAPTERS.length - 1);
    expect(chapterStep(99, -1)).toBe(CHAPTERS.length - 2);
    expect(chapterStep(3, 1, 0)).toBe(0);
  });
});

describe("chapterKeyDirection", () => {
  it("maps J to next and K to previous", () => {
    expect(chapterKeyDirection(key({ key: "j" }))).toBe(1);
    expect(chapterKeyDirection(key({ key: "K" }))).toBe(-1);
  });

  it("ignores other keys, including arrows and Space", () => {
    for (const k of ["ArrowDown", "ArrowUp", " ", "Tab", "l"]) {
      expect(chapterKeyDirection(key({ key: k }))).toBeNull();
    }
  });

  it("ignores shortcuts with modifiers and events already handled", () => {
    expect(chapterKeyDirection(key({ ctrlKey: true }))).toBeNull();
    expect(chapterKeyDirection(key({ metaKey: true }))).toBeNull();
    expect(chapterKeyDirection(key({ altKey: true }))).toBeNull();
    expect(chapterKeyDirection(key({ shiftKey: true }))).toBeNull();
    expect(chapterKeyDirection(key({ defaultPrevented: true }))).toBeNull();
  });

  it("ignores keys typed into form fields and editable content", () => {
    const input = document.createElement("input");
    const textarea = document.createElement("textarea");
    const editable = document.createElement("div");
    editable.contentEditable = "true";
    expect(chapterKeyDirection(key({ target: input }))).toBeNull();
    expect(chapterKeyDirection(key({ target: textarea }))).toBeNull();
    // jsdom does not implement isContentEditable, so set it the way browsers report it.
    Object.defineProperty(editable, "isContentEditable", { value: true });
    expect(chapterKeyDirection(key({ target: editable }))).toBeNull();
  });
});
