import type { Page } from "@playwright/test";

import { expect, test } from "./clean-browser";

import { api, signInAs } from "./support";

// REQUIRES THE RUNNING STACK (dashboard + FastAPI + seeded dev database). Not runnable against mocks.
// Edits one doctor's weekly hours and restores the original pattern afterwards.

type Session = {
  branch_id: string;
  department_id: string | null;
  weekday: number;
  start: string;
  end: string;
  slot_minutes: number;
  valid_from: string | null;
  valid_to: string | null;
  consult_mode: string;
};

async function readRoster(page: Page, doctorId: string): Promise<{ sessions: Session[]; etag: string }> {
  const response = await api(page, "GET", `/doctors/${doctorId}/schedule`);
  expect(response.status(), "read the roster").toBe(200);
  const { sessions } = (await response.json()) as { sessions: Session[] };
  return { sessions, etag: response.headers()["etag"] ?? "" };
}

/** Puts one branch's in-person week back as it was. */
async function restoreBranch(page: Page, doctorId: string, branchId: string, original: Session[]) {
  const { etag } = await readRoster(page, doctorId);
  const sessions = original
    .filter((each) => each.branch_id === branchId && each.consult_mode === "in_person")
    .map(({ department_id, weekday, start, end, slot_minutes, valid_from, valid_to }) => ({
      department_id,
      weekday,
      start,
      end,
      slot_minutes,
      valid_from,
      valid_to,
    }));
  return api(page, "PUT", `/doctors/${doctorId}/schedule`, { branch_id: branchId, sessions, confirm_affected: true }, { "If-Match": etag });
}

async function openFirstDoctorHours(page: Page): Promise<string> {
  await signInAs(page, "admin", "/admin/doctors");
  await page.getByRole("link", { name: "Hours and leave" }).first().click();
  await expect(page.getByRole("tab", { name: "Weekly hours" })).toBeVisible();
  return decodeURIComponent(new URL(page.url()).pathname.split("/").pop() ?? "");
}

test("admin edits a doctor's weekly hours with validation (E6-S3-AC1/AC2)", async ({ page }) => {
  const doctorId = await openFirstDoctorHours(page);
  const original = (await readRoster(page, doctorId)).sessions;
  let branchId: string | null = null;

  try {
    const sunday = page.getByRole("region", { name: "Sunday" });
    await sunday.getByRole("button", { name: /Add hours on Sunday|Add another block/ }).click();
    const lastStart = sunday.getByLabel("Starts").last();
    const lastEnd = sunday.getByLabel("Ends").last();

    await lastStart.fill("11:00");
    await lastEnd.fill("10:00");
    await page.getByRole("button", { name: "Save weekly hours" }).click();
    await expect(sunday.getByText("End time must be after the start time")).toBeVisible();

    await lastStart.fill("06:00");
    await lastEnd.fill("06:30");
    await sunday.getByLabel("Slot length (minutes)").last().fill("15");
    await page.getByRole("button", { name: "Save weekly hours" }).click();
    await expect(page.getByText("Weekly hours saved")).toBeVisible();

    const saved = (await readRoster(page, doctorId)).sessions;
    const added = saved.find((each) => each.weekday === 6 && each.start.startsWith("06:00") && each.slot_minutes === 15);
    expect(added, "the new Sunday block is stored").toBeTruthy();
    branchId = added?.branch_id ?? null;
  } finally {
    if (branchId !== null) {
      const restore = await restoreBranch(page, doctorId, branchId, original);
      expect(restore.status(), "restore original weekly hours").toBe(200);
    }
  }
});

test("overlapping blocks and an out-of-range slot length are refused, and changes can be discarded (E6-S3-AC2)", async ({ page }) => {
  const doctorId = await openFirstDoctorHours(page);
  const before = (await readRoster(page, doctorId)).sessions;
  let writes = 0;
  page.on("request", (request) => {
    if (request.method() === "PUT" && new URL(request.url()).pathname.endsWith("/schedule")) writes += 1;
  });

  const sunday = page.getByRole("region", { name: "Sunday" });
  const addBlock = sunday.getByRole("button", { name: /Add hours on Sunday|Add another block/ });
  await addBlock.click();
  await addBlock.click();
  const starts = sunday.getByLabel("Starts");
  const ends = sunday.getByLabel("Ends");
  const count = await starts.count();
  await starts.nth(count - 2).fill("07:00");
  await ends.nth(count - 2).fill("08:00");
  await starts.nth(count - 1).fill("07:30");
  await ends.nth(count - 1).fill("08:30");
  await sunday.getByLabel("Slot length (minutes)").nth(count - 1).fill("300");
  await page.getByRole("button", { name: "Save weekly hours" }).click();

  await expect(sunday.getByText("Overlaps the 07:00–08:00 block")).toBeVisible();
  await expect(sunday.getByText("Slots can be at most 240 minutes")).toBeVisible();
  await expect(page.getByText("Fix the highlighted times before saving.")).toBeVisible();
  await expect(starts.nth(count - 1)).toHaveAttribute("aria-invalid", "true");
  expect(writes, "nothing is sent while the hours are invalid").toBe(0);

  await page.getByRole("button", { name: "Discard changes" }).click();
  await expect(page.getByText("All changes saved.")).toBeVisible();
  await expect(starts).toHaveCount(count - 2);
  const after = (await readRoster(page, doctorId)).sessions;
  expect(after).toEqual(before);
});
