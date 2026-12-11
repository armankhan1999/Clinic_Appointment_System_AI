/*
 * The homepage is one hospital day. Each chapter is a time of day and one part of SlotSense AI.
 * Order matters: it is the scroll order, the day-rail order and the J/K order.
 */
export type Tone = "light" | "dark";

export type Chapter = {
  id: string;
  time: string;
  label: string;
  tone: Tone;
  /** CSS variable holding the chapter's sky colour. */
  sky: string;
};

export const CHAPTERS = [
  { id: "dawn", time: "07:00", label: "Before the doors open", tone: "light", sky: "--sky-dawn" },
  { id: "queue", time: "08:00", label: "The queue starts outside", tone: "light", sky: "--sky-morning" },
  { id: "booking", time: "09:30", label: "A message becomes a booking", tone: "light", sky: "--sky-mid" },
  { id: "changes", time: "11:00", label: "Plans change", tone: "light", sky: "--sky-late" },
  { id: "reminders", time: "13:00", label: "Reminders go out", tone: "light", sky: "--sky-noon" },
  { id: "handoff", time: "15:00", label: "People step in", tone: "light", sky: "--sky-afternoon" },
  { id: "desk", time: "17:00", label: "The desk sees the day", tone: "dark", sky: "--sky-dusk" },
  { id: "platform", time: "19:00", label: "From one clinic to a chain", tone: "dark", sky: "--sky-evening" },
  { id: "night", time: "21:00", label: "Lights down", tone: "dark", sky: "--sky-night" },
] as const satisfies readonly Chapter[];

export type ChapterId = (typeof CHAPTERS)[number]["id"];

export function chapterById(id: ChapterId): Chapter {
  const chapter = CHAPTERS.find((c) => c.id === id);
  if (!chapter) throw new Error(`Unknown chapter "${id}"`);
  return chapter;
}

/** Sky of the chapter after this one, for the seam gradient; the last chapter blends into itself. */
export function nextSky(id: ChapterId): string {
  const index = CHAPTERS.findIndex((c) => c.id === id);
  return (CHAPTERS[index + 1] ?? CHAPTERS[index]).sky;
}

function toMinutes(time: string): number {
  const match = /^(\d{2}):(\d{2})$/.exec(time);
  if (!match) throw new Error(`Expected HH:MM, got "${time}"`);
  return Number(match[1]) * 60 + Number(match[2]);
}

function formatMinutes(total: number): string {
  const hours = Math.floor(total / 60);
  const minutes = total % 60;
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}`;
}

/**
 * Clock shown on the day rail while a chapter scrolls by: linear from this chapter's time to the next
 * chapter's time, rounded down to 5 minutes so the digits tick rather than flicker.
 */
export function clockBetween(from: string, to: string, progress: number): string {
  const start = toMinutes(from);
  const end = toMinutes(to);
  const p = Number.isFinite(progress) ? Math.min(1, Math.max(0, progress)) : 0;
  const minutes = start + (end - start) * p;
  return formatMinutes(Math.floor(minutes / 5) * 5);
}

export function clockForChapter(index: number, progress: number): string {
  const chapter = CHAPTERS[index];
  if (!chapter) throw new Error(`No chapter at index ${index}`);
  const next = CHAPTERS[index + 1];
  return next ? clockBetween(chapter.time, next.time, progress) : chapter.time;
}

/** Index of the chapter J (+1) or K (-1) should go to, clamped to the first and last chapter. */
export function chapterStep(current: number, direction: 1 | -1, count: number = CHAPTERS.length): number {
  if (count <= 0) return 0;
  const from = Math.min(count - 1, Math.max(0, current));
  return Math.min(count - 1, Math.max(0, from + direction));
}

type KeyLike = {
  key: string;
  altKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  shiftKey: boolean;
  defaultPrevented: boolean;
  target: EventTarget | null;
};

function isTypingTarget(target: EventTarget | null): boolean {
  if (!target || typeof target !== "object" || !("tagName" in target)) return false;
  const element = target as HTMLElement;
  const tag = element.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || element.isContentEditable === true;
}

/**
 * J and K move between chapters. Never with modifiers (browser and screen-reader shortcuts), never while
 * typing, and arrow keys, Space and Tab are left alone.
 */
export function chapterKeyDirection(event: KeyLike): 1 | -1 | null {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return null;
  if (isTypingTarget(event.target)) return null;
  if (event.key === "j" || event.key === "J") return 1;
  if (event.key === "k" || event.key === "K") return -1;
  return null;
}
