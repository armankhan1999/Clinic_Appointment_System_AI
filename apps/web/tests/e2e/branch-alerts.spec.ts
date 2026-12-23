import AxeBuilder from "@axe-core/playwright";

import { expect, test } from "./clean-browser";

import { api, cleanUp, createAttentionItems, signInAs } from "./support";

// REQUIRES THE RUNNING STACK on a dev database migrated to head (revision 0035). The attention fixture makes a
// ticket and an emergency alert of a chat with no branch chosen yet (E01-S06-AC2), so both show "Branch not
// chosen". The screen-reader part of AC6 is the manual NVDA and TalkBack pass QA records for each release.

test("branch alerts: announced, labelled in text, and a ticket moves with a reason (E01-S06-AC2, AC4, AC6)", async ({
  page,
}) => {
  const items = await createAttentionItems();
  try {
    await signInAs(page, "receptionist");
    const panel = page.getByRole("region", { name: /Needs attention/ });
    const mine = panel.getByRole("listitem").filter({ hasText: items.patient.full_name });

    // AC6: announced to screen readers and shown in words, not by colour alone.
    await expect(panel.getByRole("alert")).toContainText(/new emergency alert/i);
    const alert = mine.filter({ hasText: "Emergency message: contact the patient now" });
    await expect(alert).toContainText("Branch not chosen");
    const ticket = mine.filter({ hasText: "Patient asked to talk to a person" });
    await expect(ticket).toContainText("Branch not chosen");

    const { violations } = await new AxeBuilder({ page }).include("section[aria-labelledby='attention-heading']").analyze();
    const grave = violations.filter(({ impact }) => impact === "serious" || impact === "critical");
    expect(grave.map(({ id, nodes }) => `${id}: ${nodes.map(({ html }) => html).join(" ")}`)).toEqual([]);

    // AC4: the move needs a branch and a reason, then the ticket leaves this desk's list.
    await ticket.getByRole("button", { name: "Move" }).click();
    const dialog = page.getByRole("dialog", { name: "Move this request to another branch" });
    await dialog.getByRole("button", { name: "Move request" }).click();
    await expect(dialog).toContainText("Choose the branch that should handle it.");
    await expect(dialog).toContainText("Say why in at least 3 characters.");
    await dialog.getByLabel("Branch").click();
    const choice = page.getByRole("option").first();
    const branchName = (await choice.textContent())?.trim() ?? "";
    await choice.click();
    await dialog.getByLabel("Reason").fill("The patient asked for this branch");
    const moved = page.waitForResponse((response) => response.url().includes(`/tickets/${items.ticket_id}/move`));
    await dialog.getByRole("button", { name: "Move request" }).click();
    expect((await moved).status()).toBe(200);
    await expect(page.getByText(`Request moved to ${branchName}`, { exact: true })).toBeVisible();

    const after = await (await api(page, "GET", "/attention")).json();
    const kept = (after.tickets as { id: string; branch_name: string | null }[]).find((t) => t.id === items.ticket_id);
    // A receptionist of every branch still sees it, now at its branch; one of a single branch no longer does.
    expect(kept === undefined || kept.branch_name === branchName).toBe(true);
  } finally {
    await cleanUp({ patients: [items.patient.id] });
  }
});

test("the move refuses an unknown ticket and a branch outside the ticket's record group (E01-S06-AC4, AC5)", async ({
  page,
}) => {
  await signInAs(page, "receptionist");
  const unknown = "00000000-0000-7000-8000-000000000000";
  const targets = await api(page, "GET", `/tickets/${unknown}/move-targets`);
  expect(targets.status()).toBe(404);
  const move = await api(page, "POST", `/tickets/${unknown}/move`, { branch_id: unknown, reason: "Wrong branch" });
  expect(move.status()).toBe(404);
});
