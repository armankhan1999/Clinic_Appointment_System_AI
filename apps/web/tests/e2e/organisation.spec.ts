import { expect, test } from "./clean-browser";

import { api, signInAs, uniqueLetters } from "./support";

/*
 * E01 in the browser: branches, departments, holidays and fees on Settings > Branches and departments, the
 * earliest-time search on Book appointment, and one refusal. Every change made here is undone at the end.
 */

/** A day about a year ahead, so the holiday never touches today's bookings. */
function dayNextYear(): string {
  const day = new Date();
  day.setUTCFullYear(day.getUTCFullYear() + 1);
  return day.toISOString().slice(0, 10);
}

test.describe("branches and departments", () => {
  test("an admin sees the branches, opens one, and adds then removes a holiday", async ({ page }) => {
    await signInAs(page, "admin", "/settings/organisation");
    await expect(page.getByRole("heading", { level: 1, name: "Branches and departments" })).toBeVisible();

    const branches = page.getByRole("region", { name: "Branches" }).or(page.locator("section[aria-labelledby=branches-heading]"));
    const firstBranch = branches.getByRole("link").first();
    await expect(firstBranch).toBeVisible();
    const branchName = (await firstBranch.textContent())?.trim() ?? "";
    await firstBranch.click();
    await expect(page.getByRole("heading", { level: 1, name: branchName })).toBeVisible();
    await expect(page.getByLabel("PIN code")).toBeVisible();
    await page.getByRole("link", { name: "All branches" }).click();

    await page.getByRole("tab", { name: "Departments" }).click();
    await expect(
      page.getByRole("heading", { name: "Departments and the branches that offer them" }).or(page.getByText("Departments come with the Hospital plan")),
    ).toBeVisible();

    await page.getByRole("tab", { name: "Holidays" }).click();
    const name = `E2E holiday ${uniqueLetters()}`;
    const day = dayNextYear();
    await page.getByLabel("Day").fill(day);
    await page.getByLabel("Name").fill(name);
    const added = page.waitForResponse((r) => r.url().endsWith("/api/v1/holidays") && r.request().method() === "POST");
    await page.getByRole("button", { name: "Add holiday" }).click();
    expect((await added).status()).toBe(201);

    // The list shows this year; the API confirms next year's day was stored, then the row is removed.
    const listed = await api(page, "GET", `/holidays?from=${day}&to=${day}`);
    const { items } = (await listed.json()) as { items: { id: string; name: string }[] };
    const mine = items.find((each) => each.name === name);
    expect(mine, "the new holiday is stored").toBeTruthy();
    const again = await api(page, "POST", "/holidays", { branch_id: null, date: day, name, kind: "closed", open_from: null, open_to: null });
    expect(again.status(), "the same day twice").toBe(409);
    expect((await api(page, "DELETE", `/holidays/${mine?.id}`)).status()).toBe(204);

    await page.getByRole("tab", { name: "Fees" }).click();
    await expect(page.getByRole("table").or(page.getByText("No fees yet"))).toBeVisible();
  });

  test("a receptionist cannot add a holiday", async ({ page }) => {
    await signInAs(page, "receptionist", "/");
    const refused = await api(page, "POST", "/holidays", {
      branch_id: null,
      date: dayNextYear(),
      name: "Not allowed",
      kind: "closed",
      open_from: null,
      open_to: null,
    });
    expect(refused.status()).toBe(403);
  });

  test("the booking screen offers the earliest times when the plan has branches", async ({ page }) => {
    await signInAs(page, "admin", "/book");
    await expect(page.getByRole("heading", { level: 1, name: "Book an appointment" })).toBeVisible();
    const me = await page.request.get("/api/v1/auth/me");
    const { entitlements } = (await me.json()) as { entitlements: string[] };
    const search = page.getByRole("heading", { name: "Earliest times at any branch" });
    if (entitlements.includes("F1.chain")) await expect(search).toBeVisible();
    else await expect(search).toHaveCount(0);
  });
});
