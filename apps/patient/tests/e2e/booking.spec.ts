import AxeBuilder from "@axe-core/playwright";
import type { Page, Route } from "@playwright/test";

import { expect, test } from "./browser";
import { APP_PORT, HOST } from "./stack";

// E06-S03-T04 against the contract API (server reads) and this file (the browser's session and booking calls, which
// a load balancer sends to the API in production): who, doctor, time, then one Confirm.
const TAKEN = "2031-03-17T04:30:00.000Z"; // 10:00 in Bengaluru

interface Sent {
  body: Record<string, unknown>;
  csrf: string | undefined;
  key: string | undefined;
}

async function signedIn(page: Page): Promise<Sent[]> {
  // A Secure cookie, as the API sets it; Chromium sends it to a *.localhost host over plain HTTP too.
  await page.context().addCookies([{ name: "__Host-ss_pt", value: "contract-session", url: `https://${HOST}:${APP_PORT}`, secure: true }]);
  const sent: Sent[] = [];
  await page.route("**/api/patient/v1/session", (route: Route) =>
    route.fulfill({ json: { csrf_token: "contract-csrf", phone_last4: "0100" }, headers: { "Cache-Control": "no-store" } }),
  );
  await page.route("**/api/patient/v1/appointments", async (route: Route) => {
    const request = route.request();
    const body = request.postDataJSON() as Record<string, unknown>;
    sent.push({ body, csrf: request.headers()["x-csrf-token"], key: request.headers()["idempotency-key"] });
    if (body.start === TAKEN) {
      await route.fulfill({
        status: 409,
        contentType: "application/problem+json",
        body: JSON.stringify({ type: "urn:slotsense:problem:slot-taken", title: "Slot taken", status: 409, code: "SLOT_TAKEN", request_id: "e2e" }),
      });
      return;
    }
    await route.fulfill({
      status: 201,
      json: {
        appointment_id: "0190a000-0000-7000-8000-0000000000a1",
        reference: "A-1042",
        status: "booked",
        person_name: "Rohan Verma",
        relationship: "child",
        date_of_birth: "2015-07-03",
        doctor_name: "Dr. Test 01",
        slot: { branch_id: "0190a000-0000-7000-8000-0000000000b1", branch_name: "Indiranagar", start: body.start, end: body.start, time_zone: "Asia/Kolkata" },
        fee_paise: 80000,
      },
    });
  });
  return sent;
}

test("a caregiver books a doctor for their son in four steps, with his name and birth date up to the Confirm (AC3)", async ({ page }) => {
  const sent = await signedIn(page);
  await page.goto("/en/book");
  await expect(page.getByRole("heading", { level: 1, name: "Book a visit" })).toBeVisible();
  await page.getByLabel("Rohan Verma (child, 03 Jul 2015)").check();
  await page.getByRole("button", { name: "Continue" }).click();

  await expect(page.getByRole("heading", { name: "Choose a doctor" })).toBeVisible();
  await page.getByLabel("Specialty or department").fill("cardio");
  await page.getByRole("button", { name: "Find" }).click();
  await page.getByRole("link", { name: /Dr\. Test 01/ }).click();

  await expect(page.getByRole("heading", { name: "Choose a time: Dr. Test 01" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 3 })).toHaveCount(2);
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await page.getByRole("link", { name: "9:30 am" }).first().click();

  const summary = page.getByRole("definition");
  await expect(summary.nth(0)).toHaveText("Rohan Verma (child, 03 Jul 2015)");
  await expect(summary.nth(1)).toHaveText("Dr. Test 01");
  await expect(summary.nth(2)).toHaveText("Indiranagar");
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  expect(sent).toHaveLength(0); // nothing is booked before the Confirm
  await page.getByRole("button", { name: "Confirm booking" }).click();

  await expect(page.getByRole("status").getByText("The visit is booked")).toBeVisible();
  await expect(page.getByText("A-1042")).toBeVisible();
  await expect(page.getByRole("button", { name: "Confirm booking" })).toHaveCount(0);
  expect(sent).toHaveLength(1);
  expect(sent[0].body).toEqual({
    person_id: "0190a000-0000-7000-8000-000000000002",
    doctor: "dr-test-01",
    branch_id: "0190a000-0000-7000-8000-0000000000b1",
    start: "2031-03-17T04:00:00.000Z",
  });
  expect(sent[0].csrf).toBe("contract-csrf");
  expect(sent[0].key).toMatch(/^[0-9a-f-]{36}$/);
});

test("a time taken before the Confirm says so and leads back to the free times", async ({ page, cleanBrowser }) => {
  cleanBrowser.refusals.push("/api/patient/v1/appointments");
  await signedIn(page);
  const person = "0190a000-0000-7000-8000-000000000001";
  await page.goto(`/en/book?for=${person}&doctor=dr-test-01`);
  await page.getByRole("link", { name: "10:00 am" }).click();
  await page.getByRole("button", { name: "Confirm booking" }).click();
  const alert = page.getByRole("alert");
  await expect(alert.getByText("That time was just booked. Pick another time.")).toBeVisible();
  await alert.getByRole("link", { name: "Choose another time" }).click();
  await expect(page.getByRole("heading", { name: "Choose a time: Dr. Test 01" })).toBeVisible();
});

test("a doctor's page books with that doctor, and a changed link starts the step again", async ({ page }) => {
  await signedIn(page);
  await page.goto("/en/doctors/dr-test-02");
  await page.getByRole("link", { name: "Book a visit" }).click();
  await page.getByLabel("Asha Verma (self, 14 Feb 1985)").check();
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("heading", { name: "Choose a time: Dr. Test 02" })).toBeVisible();

  await page.goto("/en/book?for=0190a000-0000-7000-8000-000000000001&doctor=dr-test-02&branch=0190a000-0000-7000-8000-0000000000b1&start=2031-03-20T03:30:00.000Z");
  await expect(page.getByText("That time is no longer free. Choose another time.")).toBeVisible();
  await page.goto("/hi/book?for=0190a000-0000-7000-8000-000000000001&doctor=dr-test-02");
  await expect(page.getByRole("heading", { name: "समय चुनें: Dr. Test 02" })).toBeVisible();
});
