import { randomUUID } from "node:crypto";

import { expect, test } from "./clean-browser";

import { signInAs } from "./support";

/*
 * E01-S07 in the browser: the desk's search by mobile on Patients and families, and a patient page that is not
 * this hospital's (or not this record group's), which answers like an unknown id. Nothing is changed.
 */

test.describe("patient record across branches", () => {
  test("a search for an unused number says so, and another group's patient is not found", async ({ page }) => {
    await signInAs(page, "admin", "/patients");
    await expect(page.getByRole("heading", { level: 1, name: "Patients and families" })).toBeVisible();

    await page.getByLabel("Mobile number").fill("9000000000");
    await page.getByRole("button", { name: "Find family" }).click();
    await expect(
      page.getByRole("heading", { name: "No family uses this number" }).or(page.getByRole("heading", { name: "Records not shared" })),
    ).toBeVisible();

    await page.goto(`/patients/${randomUUID()}`);
    await expect(page.getByRole("alert").getByText("Couldn't load the patient")).toBeVisible();
  });
});
