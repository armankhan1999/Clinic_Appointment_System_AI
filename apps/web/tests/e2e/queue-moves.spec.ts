import { randomUUID } from "node:crypto";

import AxeBuilder from "@axe-core/playwright";
import type { Locator, Page } from "@playwright/test";
import { z } from "zod";

import { expect, test } from "./clean-browser";

import { api, cleanUp, createQueueTokens, signInAs, type QueueFixture, type Role } from "./support";

// REQUIRES THE RUNNING STACK and a plan with the OPD queue (F13). E13-S03 on /queue with rows from
// tests.e2e_support.queue_fixture: two marked walk-in patients waiting for the first doctor in session today
// (fictional phones and no Telegram, so the transfer messages nobody), and a marked doctor with no hours for the
// break, so no real doctor's queue stops. The front desk moves one patient up and transfers the other, then pauses
// and resumes the marked doctor's queue; a branch admin, who may not run the desk, gets 403. Clean-up cancels the
// tokens (their history is append-only), deletes the patients as the app does and deletes the marked doctor.
// AC6: the move up is made with the keyboard only, and the open transfer form passes an axe scan.

const tokenSchema = z.object({
  token_id: z.string(),
  label: z.string(),
  kind: z.string(),
  doctor_id: z.string().nullable(),
  priority_reason: z.string().nullable(),
  room: z.string().nullable(),
});
const boardSchema = z.object({
  items: z.array(z.object({ position: z.number(), token: tokenSchema })),
  paused_until: z.string().nullable(),
});

test.describe.configure({ mode: "serial" });

let rows: QueueFixture | undefined;

function fixture(): QueueFixture {
  if (!rows) throw new Error("the queue fixture did not run");
  return rows;
}

test.beforeAll(async () => {
  rows = await createQueueTokens(2);
});

test.afterAll(async () => {
  if (!rows) return;
  const patients = rows.patients.map((each) => each.id);
  const result = await cleanUp({ patients, doctors: [rows.break_doctor.id] });
  expect([...result.retired].sort(), "both patients retired with their tokens").toEqual([...patients].sort());
  expect(result.deleted.doctors, "the break doctor deleted").toEqual([rows.break_doctor.id]);
});

async function board(page: Page, doctorId: string) {
  const res = await api(page, "GET", `/queue?branch_id=${fixture().branch_id}&doctor_id=${doctorId}`);
  expect(res.status(), "GET /queue").toBe(200);
  return boardSchema.parse(await res.json());
}

async function openQueue(page: Page, role: Role, doctorId: string) {
  await signInAs(page, role, "/queue");
  await expect(page.getByRole("heading", { level: 1, name: "OPD check-in" })).toBeVisible();
  await page.getByLabel("Branch").selectOption(fixture().branch_id);
  await page.getByLabel("Doctor", { exact: true }).selectOption(doctorId);
}

/** Focus arrives by Tab, as a keyboard user gets there, and shows a ring. */
async function tabTo(page: Page, target: Locator) {
  await target.focus();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Tab");
  await expect(target).toBeFocused();
  expect(await target.evaluate((el) => el.matches(":focus-visible") && getComputedStyle(el).boxShadow !== "none"), "a visible focus ring").toBe(true);
}

function answerTo(page: Page, path: string) {
  return page.waitForResponse((r) => r.url().endsWith(`/api/v1${path}`) && r.request().method() === "POST");
}

test("the front desk moves a waiting patient up for a listed reason, with the keyboard only", async ({ page }) => {
  const { from_doctor: doctor, tokens } = fixture();
  const [first, second] = tokens;
  await openQueue(page, "receptionist", doctor.id);

  const opener = page.getByRole("button", { name: `Move up ${second.label}` });
  await tabTo(page, opener);
  await page.keyboard.press("Enter");
  const reason = page.getByLabel("Reason");
  await expect(reason, "the form takes focus").toBeFocused();
  await expect(page.getByRole("button", { name: "Move up", exact: true }), "a reason is required").toBeDisabled();
  await page.keyboard.press("ArrowDown");
  await expect(reason).toHaveValue("elderly");
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Move up", exact: true })).toBeFocused();
  const answered = answerTo(page, `/queue/tokens/${second.id}/priority`);
  await page.keyboard.press("Enter");
  expect((await answered).status(), "POST priority").toBe(200);
  await expect(page.getByText(`${second.label} moved up`, { exact: true })).toBeVisible();
  await expect(opener, "focus goes back to the button").toBeFocused();

  const next = page.getByRole("list", { name: "Next, in call order" });
  await expect(next.getByRole("listitem").filter({ hasText: second.label })).toContainText("Priority: Elderly");
  const ours = (await board(page, doctor.id)).items.filter((each) => [first.id, second.id].includes(each.token.token_id));
  expect(ours.map((each) => each.token.token_id), "the moved-up patient is called first").toEqual([second.id, first.id]);
  expect(ours[0].token).toMatchObject({ kind: "priority", priority_reason: "elderly" });
});

test("the front desk transfers a waiting patient to a doctor in session, in a named room", async ({ page }) => {
  const { from_doctor: from, to_doctor: to, tokens } = fixture();
  const [first] = tokens;
  await openQueue(page, "receptionist", from.id);

  const opener = page.getByRole("button", { name: `Transfer ${first.label}` });
  await opener.click();
  await expect(page.getByLabel("To doctor"), "the form takes focus").toBeFocused();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(opener, "Cancel gives focus back").toBeFocused();
  await opener.click();
  const { violations } = await new AxeBuilder({ page }).include("main").analyze();
  const grave = violations.filter(({ impact }) => impact === "serious" || impact === "critical");
  expect(grave.map(({ id, nodes }) => `${id}: ${nodes.map(({ html }) => html).join(" ")}`)).toEqual([]);
  const room = page.getByLabel("Room", { exact: true });
  await room.fill("evil.example/x");
  await expect(room, "a room that could read as a link").toHaveAttribute("aria-invalid", "true");
  await room.fill("14");
  await expect(room).toHaveAttribute("aria-invalid", "false");
  const transfer = page.getByRole("button", { name: "Transfer", exact: true });
  await expect(transfer, "no doctor chosen yet").toBeDisabled();
  await page.getByLabel("To doctor").selectOption(to.id);
  const answered = answerTo(page, `/queue/tokens/${first.id}/transfer`);
  await transfer.click();
  const answer = await answered;
  expect(answer.status(), "POST transfer").toBe(200);
  expect(answer.request().headers()["idempotency-key"], "the transfer carries a key").toBeTruthy();
  await expect(page.getByText(`${first.label} transferred`, { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: `Transfer ${first.label}` }), "gone from this queue").toHaveCount(0);

  const moved = (await board(page, to.id)).items.find((each) => each.token.token_id === first.id);
  expect(moved?.token, "the token keeps its label in the new queue").toMatchObject({ label: first.label, room: "14", doctor_id: to.id });
  await page.getByLabel("Doctor", { exact: true }).selectOption(to.id);
  const there = page.getByRole("list", { name: "Next, in call order" }).getByRole("listitem").filter({ hasText: first.label });
  await expect(there).toContainText("Room 14");
});

test("the front desk pauses a doctor's queue for a break and resumes it", async ({ page }) => {
  const { break_doctor: doctor, branch_id: branchId } = fixture();
  await openQueue(page, "receptionist", doctor.id);

  await page.getByRole("button", { name: "Pause for a break" }).click();
  const minutes = page.getByLabel("Break length in minutes");
  await minutes.fill("2");
  await expect(page.getByRole("button", { name: "Start break" }), "under 5 minutes").toBeDisabled();
  await minutes.fill("5");
  const paused = answerTo(page, `/queue/doctors/${doctor.id}/pause`);
  await page.getByRole("button", { name: "Start break" }).click();
  const answer = await paused;
  expect(answer.status(), "POST pause").toBe(200);
  expect(answer.request().headers()["idempotency-key"], "the pause carries a key").toBeTruthy();
  await expect(page.getByRole("status").filter({ hasText: "On a break until" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Call next" })).toBeDisabled();

  const refused = await api(page, "POST", `/queue/doctors/${doctor.id}/call-next`, { branch_id: branchId }, { "Idempotency-Key": randomUUID() });
  expect(refused.status(), "Call next during the break").toBe(409);
  expect(((await refused.json()) as { code: string }).code).toBe("QUEUE_PAUSED");

  const resumed = answerTo(page, `/queue/doctors/${doctor.id}/resume`);
  await page.getByRole("button", { name: "Resume now" }).click();
  expect((await resumed).status(), "POST resume").toBe(200);
  await expect(page.getByRole("status").filter({ hasText: "On a break until" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Pause for a break" })).toBeVisible();
  expect((await board(page, doctor.id)).paused_until, "the queue runs again").toBeNull();
});

test("a branch admin sees the waiting list but may not run the desk: a pause is 403", async ({ page }) => {
  const { from_doctor: from, break_doctor: doctor, branch_id: branchId, tokens } = fixture();
  await openQueue(page, "admin", from.id);

  await expect(page.getByRole("heading", { level: 2, name: "Waiting", exact: true })).toBeVisible();
  await expect(page.getByRole("list", { name: "Waiting, in call order" })).toContainText(tokens[1].label);
  await expect(page.getByRole("button", { name: "Pause for a break" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Call next" })).toHaveCount(0);

  const refused = await api(page, "POST", `/queue/doctors/${doctor.id}/pause`, { branch_id: branchId, minutes: 5 }, { "Idempotency-Key": randomUUID() });
  expect(refused.status(), "POST pause as branch admin").toBe(403);
  expect((await board(page, doctor.id)).paused_until, "nothing was paused").toBeNull();
});
