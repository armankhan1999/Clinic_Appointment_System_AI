import type { Page, Response } from "@playwright/test";
import { z } from "zod";

import { expect, test } from "./clean-browser";

import { api, cleanUp, createAppointments, createPayer, deactivatePayer, signInAs, submitLogin, uniqueLetters } from "./support";

// REQUIRES THE RUNNING STACK, a hospital whose plan includes F20 and revisions p013 and 0056 (the TPA desk role
// finds patients). Neither E2E account holds an insurance permission, so the second test makes a throwaway account
// and the admin gives it the TPA desk role at the admin's branch; only a hospital-wide finance manager adds payers,
// so a fixture makes the payer. It leaves on dev what the app cannot delete: that account (switched off), the payer
// (switched off), one synthetic patient and one case whose pre-authorisation request is voided, so no IRDAI timer
// stays armed. No step messages a patient: insurance step notifications are not built yet (E20-S05-T02).

function answer(page: Page, method: string, path: RegExp): Promise<Response> {
  return page.waitForResponse((response) => response.request().method() === method && path.test(new URL(response.url()).pathname));
}

const created = z.object({ id: z.string() });
const me = z.object({ branches: z.array(z.object({ id: z.string() })).min(1) });

test.describe("cashless insurance (E20)", () => {
  for (const role of ["admin", "receptionist"] as const) {
    test(`${role} without an insurance role gets no access and the API is not asked`, async ({ page }) => {
      const asked: string[] = [];
      page.on("request", (request) => {
        const { pathname } = new URL(request.url());
        if (/^\/api\/v1\/(payers|insurance-)/.test(pathname)) asked.push(`${request.method()} ${pathname}`);
      });
      await signInAs(page, role, "/settings/insurance");
      await expect(page.getByText("Your role doesn't include this page. Ask your admin if you need it.")).toBeVisible();
      await page.goto("/insurance");
      await expect(page.getByText("Your role doesn't include this page. Ask your admin if you need it.")).toBeVisible();
      await expect(page.getByRole("link", { name: "Cashless insurance" })).toHaveCount(0);
      expect(asked, "no insurance request was made").toEqual([]);
    });
  }

  test("a TPA desk finds the patient, opens a case, records a step, corrects it and exports the timeline", async ({ page, browser }) => {
    test.setTimeout(240_000);
    const username = `e2e_tmp_tpa_${uniqueLetters(8)}`;
    const password = `tpa-${uniqueLetters(16)}`;
    const patient = (await createAppointments(["--count", "0", "--label", "Insurance"])).patient;
    let payer: { id: string; name: string } | null = null;
    let staffId: string | null = null;
    let caseOpened = false;

    try {
      payer = await createPayer();
      await signInAs(page, "admin", "/");
      const account = await api(page, "POST", "/staff-users", { username, display_name: "Playwright TPA", role: "receptionist", password }, {
        "Idempotency-Key": crypto.randomUUID(),
      });
      expect(account.status(), "POST /staff-users").toBe(201);
      staffId = created.parse(await account.json()).id;
      const branch = me.parse(await (await api(page, "GET", "/auth/me")).json()).branches[0];
      const member = await api(page, "GET", `/staff/${staffId}`);
      const roles = await api(page, "PUT", `/staff/${staffId}/roles`, { roles: [{ role: "tpa_desk_executive", branch_id: branch.id }] }, {
        "If-Match": member.headers()["etag"] ?? "",
      });
      expect(roles.status(), "PUT /staff/{id}/roles").toBe(200);

      const desk = await (await browser.newContext()).newPage();
      try {
        await desk.goto("/login?next=%2Fsettings%2Finsurance");
        expect(await submitLogin(desk, username, password), "the TPA account signs in").toBe(200);

        // Settings are read-only for the TPA desk (payers.read): no save, no add.
        await expect(desk.getByRole("heading", { level: 1, name: "Insurance settings" })).toBeVisible();
        await expect(desk.getByLabel("Days an estimate stays valid")).toBeDisabled();
        await expect(desk.getByRole("button", { name: "Save validity" })).toHaveCount(0);
        await expect(desk.getByRole("button", { name: "Add payer" })).toHaveCount(0);
        await expect(desk.getByText(payer.name)).toBeVisible();

        // A case: the patient is found by mobile number at the branch; the case copies the payer's documents.
        await desk.goto("/insurance");
        await expect(desk.getByRole("heading", { level: 1, name: "Cashless insurance" })).toBeVisible();
        await desk.getByRole("button", { name: "Open a case" }).click();
        await desk.getByRole("button", { name: "Open case" }).click();
        await expect(desk.getByText("Choose the branch, the payer and the patient.")).toBeVisible();
        await desk.getByLabel("Branch").selectOption(branch.id);
        await desk.getByLabel("Payer").selectOption(payer.id);
        // Fixture patients carry fictional NANP 555 numbers so nothing can reach a real person, and the search takes
        // Indian mobiles only: a 422 for the number (not a 403) shows the TPA desk passed the permission check.
        const searched = answer(desk, "POST", /^\/api\/v1\/persons\/search$/);
        await desk.getByLabel("Patient's mobile number").fill(patient.phone);
        await desk.getByRole("button", { name: "Find" }).click();
        const search = await searched;
        expect(search.status(), "the TPA desk may search patients").toBe(422);
        expect(JSON.stringify(await search.json())).toContain("invalid_mobile");

        // The case itself is opened through the API with the fixture patient, then followed on the case page.
        const csrf = ((await (await desk.request.get("/api/v1/auth/me")).json()) as { csrf_token: string }).csrf_token;
        const opened = await desk.request.post("/api/v1/insurance-cases", {
          headers: { "X-CSRF-Token": csrf, "Idempotency-Key": crypto.randomUUID(), "Content-Type": "application/json" },
          data: JSON.stringify({ patient_id: patient.id, branch_id: branch.id, payer_id: payer.id, policy_number: "PW/2026/40417" }),
        });
        expect(opened.status(), "POST /insurance-cases").toBe(201);
        caseOpened = true;
        const caseId = ((await opened.json()) as { case: { id: string } }).case.id;
        await desk.goto(`/insurance/${caseId}`);
        await expect(desk.getByRole("heading", { level: 1, name: /^Case INS-\d{6}$/ })).toBeVisible();
        await expect(desk.getByText("Policy card")).toBeVisible();

        // A step takes the server's time; a second request while one waits is refused; a correction voids it.
        await desk.getByLabel("Step", { exact: true }).selectOption("preauth_submitted");
        await desk.getByRole("button", { name: "Record step" }).click();
        await expect(desk.getByText("Step recorded")).toBeVisible();
        await expect(desk.getByText(/Pre-authorisation: waiting \d+ min of 1 h/)).toBeVisible();
        const refused = answer(desk, "POST", /\/events$/);
        await desk.getByRole("button", { name: "Record step" }).click();
        expect((await refused).status(), "a second pre-authorisation request").toBe(409);
        await expect(desk.getByText("Nothing was recorded")).toBeVisible();

        await desk.getByLabel("A correction").check();
        await desk.getByRole("button", { name: "Record correction" }).click();
        await expect(desk.getByText("Choose the entry to correct and give the reason.")).toBeVisible();
        await desk.getByLabel("Entry to correct").selectOption({ label: "1. Pre-authorisation requested" });
        await desk.getByLabel("Reason for the correction").fill("Recorded on the wrong case by Playwright");
        await desk.getByRole("button", { name: "Record correction" }).click();
        await expect(desk.getByText("Correction recorded")).toBeVisible();
        await expect(desk.getByText("(voided by a correction)")).toBeVisible();
        await expect(desk.getByText(/Pre-authorisation: waiting/)).toHaveCount(0);

        const detail = await desk.request.get(`/api/v1/insurance-cases/${caseId}`);
        expect(detail.status()).toBe(200);
        const body = (await detail.json()) as { case: { policy_number_last4: string }; steps: { event: string; voided: boolean; source: string }[] };
        expect(body.case.policy_number_last4).toBe("0417");
        expect(body.steps.map((s) => [s.event, s.voided, s.source])).toEqual([
          ["preauth_submitted", true, "desk"],
          ["correction", false, "desk"],
        ]);
        const pdf = await desk.request.get(`/api/v1/insurance-cases/${caseId}/timeline.pdf`);
        expect([pdf.status(), pdf.headers()["content-type"]]).toEqual([200, "application/pdf"]);
        expect((await pdf.body()).subarray(0, 4).toString()).toBe("%PDF");
        expect((await desk.request.get(`/api/v1/insurance-cases/${crypto.randomUUID()}`)).status(), "an unknown case").toBe(404);
      } finally {
        await desk.context().close();
      }
    } finally {
      if (staffId) expect((await api(page, "PATCH", `/staff-users/${staffId}`, { active: false })).status(), "account switched off").toBe(200);
      if (payer) await deactivatePayer(payer.id);
      if (!caseOpened) await cleanUp({ patients: [patient.id] }); // a patient with a case cannot be deleted
    }
  });
});
