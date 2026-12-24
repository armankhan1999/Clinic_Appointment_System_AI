import type { Page, Response } from "@playwright/test";

import { expect, test } from "./clean-browser";

import { signInAs } from "./support";

// REQUIRES THE RUNNING STACK and a hospital whose plan includes F19 (online payments). Read-only: it creates
// no rows. Neither E2E account holds payments.counter (only the Cashier role does), so the counter QR itself
// is covered by the backend's test_counter_qr.py; here both roles get the no-access page for it.

function answer(page: Page, method: string, path: string): Promise<Response> {
  return page.waitForResponse(
    (response) => response.request().method() === method && new URL(response.url()).pathname === `/api/v1${path}`,
  );
}

test.describe("payments (E19)", () => {
  test("a clinic admin sees the payment rules and cannot change them", async ({ page }) => {
    const rules = answer(page, "GET", "/payment-rules");
    await signInAs(page, "admin", "/settings/payments");
    expect((await rules).status(), "GET /payment-rules").toBe(200);
    await expect(page.getByRole("heading", { level: 1, name: "Payment settings" })).toBeVisible();
    await expect(page.getByText("You can see these rules; a finance admin changes them.")).toBeVisible();
    await expect(page.getByLabel("Hold a slot for payment (minutes)")).toBeDisabled();
    await expect(page.getByLabel("Counter QR stays open (minutes)")).toBeDisabled();
    await expect(page.getByRole("button", { name: "Save payment rules" })).toHaveCount(0);
  });

  test("the front desk lists payment requests; the refund list stays with finance", async ({ page }) => {
    const intents = answer(page, "GET", "/payment-intents");
    await signInAs(page, "receptionist", "/payments");
    expect((await intents).status(), "GET /payment-intents").toBe(200);
    await expect(page.getByRole("heading", { level: 1, name: "Payments" })).toBeVisible();

    // The front desk may ask for a refund (refunds.request) but not read the list (refunds.read).
    const listed: string[] = [];
    page.on("request", (request) => {
      if (new URL(request.url()).pathname === "/api/v1/refund-requests") listed.push(request.method());
    });
    await page.goto("/payments/refunds");
    await expect(page.getByRole("heading", { level: 1, name: "Refunds" })).toBeVisible();
    await expect(page.getByText("You can request refunds from the Payments page; finance sees the list here.")).toBeVisible();
    expect(listed, "no refund list was asked for").toEqual([]);
  });

  for (const role of ["admin", "receptionist"] as const) {
    test(`the counter is a cashier's page: ${role} gets no access and no request is made`, async ({ page }) => {
      const asked: string[] = [];
      page.on("request", (request) => {
        const url = new URL(request.url());
        if (url.pathname.startsWith("/api/v1/payment-intents") || url.pathname.startsWith("/api/v1/counter")) {
          asked.push(`${request.method()} ${url.pathname}`);
        }
      });
      await signInAs(page, role, "/payments/counter");
      await expect(page.getByText("Your role doesn't include this page. Ask your admin if you need it.")).toBeVisible();
      await expect(page.getByRole("link", { name: "Counter" })).toHaveCount(0);
      expect(asked, "the counter asked the API for nothing").toEqual([]);
    });
  }
});
