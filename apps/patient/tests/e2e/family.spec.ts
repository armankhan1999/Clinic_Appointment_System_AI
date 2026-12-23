import AxeBuilder from "@axe-core/playwright";
import type { Page, Route } from "@playwright/test";

import { expect, test } from "./browser";
import { APP_PORT, HOST } from "./stack";

// E06-S08 against the contract API (the server's GET /family) and this file (the browser's edit and removal calls):
// a date of birth waits for the holder's code, a removal with a visit ahead names the visit.
const ASHA = "0190a000-0000-7000-8000-000000000001";
const ROHAN = "0190a000-0000-7000-8000-000000000002";
const ROHAN_LINK = "0190a000-0000-7000-8000-0000000000f2";
const CHALLENGE = "0190a000-0000-7000-8000-0000000000d1";

interface Call {
  method: string;
  path: string;
  body: Record<string, unknown> | null;
  key: string | undefined;
}

async function signedIn(page: Page): Promise<Call[]> {
  await page.context().addCookies([
    {
      name: "__Host-ss_pt",
      value: "contract-session",
      url: `https://${HOST}:${APP_PORT}`,
      secure: true,
    },
  ]);
  await page.route("**/api/patient/v1/session", (route: Route) =>
    route.fulfill({
      json: { csrf_token: "contract-csrf", phone_last4: "0100" },
      headers: { "Cache-Control": "no-store" },
    }),
  );
  const calls: Call[] = [];
  await page.route("**/api/patient/v1/family/*", async (route: Route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const body = request.method() === "PATCH" ? (request.postDataJSON() as Record<string, unknown>) : null;
    calls.push({
      method: request.method(),
      path,
      body,
      key: request.headers()["idempotency-key"],
    });
    if (request.method() === "DELETE") {
      await route.fulfill({
        status: 409,
        contentType: "application/problem+json",
        body: JSON.stringify({
          type: "urn:slotsense:problem:conflict",
          title: "Conflict",
          status: 409,
          code: "CONFLICT",
          request_id: "e2e",
          reason: "visit_ahead",
          appointment_id: "0190a000-0000-7000-8000-0000000000a1",
          appointment_ref: "A-1042",
          start: "2031-03-17T04:30:00+00:00",
          doctor_name: "Dr. Test 01",
          time_zone: "Asia/Kolkata",
        }),
      });
      return;
    }
    const member = {
      person_id: ROHAN,
      link_id: ROHAN_LINK,
      full_name: "Rohan Verma",
      relationship: "child",
      date_of_birth: "2015-07-03",
      sex: "male",
      can_book: true,
      is_guardian: true,
      date_of_birth_waiting: body?.code !== undefined,
    };
    await route.fulfill({
      json:
        body?.code === undefined
          ? {
              member,
              code_sent: { challenge_id: CHALLENGE, destination_last4: "0100" },
              review: null,
            }
          : {
              member,
              code_sent: null,
              review: {
                change_request_id: "0190a000-0000-7000-8000-0000000000e1",
                date_of_birth: "2015-06-03",
              },
            },
    });
  });
  return calls;
}

test("a new date of birth asks for the holder's code, then waits for the hospital (E06-S08-AC3)", async ({ page }) => {
  const calls = await signedIn(page);
  await page.goto("/family");
  const rohan = page.getByRole("listitem").filter({ hasText: "Rohan Verma" });
  await rohan.getByRole("button", { name: "Change details" }).click();
  await rohan.getByLabel("Date of birth").fill("2015-06-03");
  await rohan.getByRole("button", { name: "Save changes" }).click();

  const code = rohan.getByLabel("Code");
  await expect(code).toBeFocused();
  await expect(code).toHaveAttribute("autocomplete", "one-time-code");
  await expect(rohan.getByText("the number ending 0100")).toBeVisible();
  expect(calls[0]).toMatchObject({
    method: "PATCH",
    path: `/api/patient/v1/family/${ROHAN}`,
    body: { date_of_birth: "2015-06-03" },
  });
  expect(calls[0].body).not.toHaveProperty("full_name");

  await code.fill("123456");
  await rohan.getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByRole("status")).toContainText("The new date of birth goes to the hospital to check");
  expect(calls[1].body).toEqual({
    date_of_birth: "2015-06-03",
    challenge_id: CHALLENGE,
    code: "123456",
  });
  expect(calls[1].key).toBeTruthy();
  expect(calls[1].key).not.toBe(calls[0].key);

  const findings = await new AxeBuilder({ page }).analyze();
  expect(findings.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
});

test("removing a person with a visit ahead names the visit, and the holder cannot remove themself (E06-S08-AC2)", async ({
  page,
  cleanBrowser,
}) => {
  cleanBrowser.refusals.push(`/api/patient/v1/family/${ROHAN_LINK}`);
  const calls = await signedIn(page);
  await page.goto("/family");
  const asha = page.getByRole("listitem").filter({ hasText: "Asha Verma" });
  await expect(asha.getByRole("button", { name: "Remove" })).toHaveCount(0);

  const rohan = page.getByRole("listitem").filter({ hasText: "Rohan Verma" });
  await rohan.getByRole("button", { name: "Remove" }).click();
  await expect(rohan.getByRole("button", { name: "Keep" })).toBeFocused();
  await rohan.getByRole("button", { name: "Remove" }).last().click();
  const refusal = rohan.getByRole("alert");
  await expect(refusal).toContainText("Rohan Verma has a visit with Dr. Test 01");
  await expect(refusal).toContainText("10:00");
  expect(calls).toEqual([
    {
      method: "DELETE",
      path: `/api/patient/v1/family/${ROHAN_LINK}`,
      body: null,
      key: undefined,
    },
  ]);
  expect(calls.some((call) => call.path.endsWith(ASHA))).toBe(false);
});
