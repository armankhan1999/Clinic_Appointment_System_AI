import AxeBuilder from "@axe-core/playwright";

import { expect, test } from "./clean-browser";

import { api, cleanUp, signInAs, uniqueName } from "./support";

// REQUIRES THE RUNNING STACK on a dev database migrated to head. The admin creates a doctor, completes the
// profile and saves it as a draft (E09-S01-AC1); the same person cannot publish it, which needs a second person
// with profile.publish, so that part is checked by the API's answer here and end to end by the backend's
// integration test (tests/integration/org/test_doctor_profiles.py). The NVDA and TalkBack part of AC7 is the
// manual pass QA records for each release.

test("doctor profile: saved as a draft, keyboard reachable, and only someone else may publish (E09-S01-AC1, AC7)", async ({
  page,
}) => {
  await signInAs(page, "admin");
  const created = await api(page, "POST", "/doctors", { name: uniqueName("Dr Profile"), specialty: "Orthopaedics" });
  expect(created.status()).toBe(201);
  const doctor = (await created.json()) as { id: string; name: string };
  try {
    await page.goto(`/admin/doctors/${doctor.id}`);
    await page.getByRole("tab", { name: "Profile" }).click();
    await expect(page.getByText("Draft: not shown to patients")).toBeVisible();

    await page.getByLabel("Qualifications").fill("MBBS, MS (Orthopaedics)");
    await page.getByLabel("Medical council").fill("Karnataka Medical Council");
    await page.getByLabel("Council registration number").fill("KMC-000123");
    await page.getByLabel("Languages").fill("en, english!");
    await page.getByRole("button", { name: "Save as draft" }).click();
    await expect(page.getByText("Use a language tag such as hi or en-IN.")).toBeVisible();

    await page.getByLabel("Languages").fill("en, hi");
    await page.getByRole("button", { name: "Save as draft" }).click();
    await expect(page.getByText("Profile saved as a draft")).toBeVisible();
    await expect(page.getByRole("note")).toContainText("someone else with publishing rights must publish");
    await expect(page.getByRole("button", { name: "Publish profile" })).toHaveCount(0);

    const read = await api(page, "GET", `/doctors/${doctor.id}/profile`);
    const own = await api(page, "POST", `/doctors/${doctor.id}/profile/publish`, undefined, { "If-Match": read.headers()["etag"] });
    expect(own.status()).toBe(403);
    expect(((await own.json()) as { code: string }).code).toBe("SEGREGATION_OF_DUTIES");

    // AC7: keyboard order reaches the editor's controls, and axe finds nothing serious.
    await page.getByLabel("Specialty").focus();
    await page.keyboard.press("Tab");
    await expect(page.getByLabel("Qualifications")).toBeFocused();
    const { violations } = await new AxeBuilder({ page }).include("[role='tabpanel']:not([hidden])").analyze();
    const grave = violations.filter(({ impact }) => impact === "serious" || impact === "critical");
    expect(grave.map(({ id, nodes }) => `${id}: ${nodes.map(({ html }) => html).join(" ")}`)).toEqual([]);
  } finally {
    await cleanUp({ doctors: [doctor.id] });
  }
});
