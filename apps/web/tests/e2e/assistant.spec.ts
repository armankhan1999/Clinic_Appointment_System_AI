import { expect, test } from "./clean-browser";

import { api, signInAs } from "./support";

// REQUIRES THE RUNNING STACK with tenant revisions through 0035 and platform p010 (E10). Not run against the
// dev database until a person applies them. Read-only except where a test says otherwise: the kill-switch
// test never switches AI off, and Suggest reply creates a draft that is never sent.

test.describe("AI assistant for staff (E10, P6-S08)", () => {
  test("the chain admin reads the assistant settings, the AI switch and the usage", async ({ page }) => {
    await signInAs(page, "admin", "/inbox");
    const settings = await api(page, "GET", "/assistant/settings");
    expect(settings.status(), "GET /assistant/settings").toBe(200);
    expect(settings.headers()["etag"], "settings carry their version").toBeTruthy();
    const body = (await settings.json()) as { enabled: boolean; languages: string[] };
    expect(body.languages).toContain("en");

    const sw = await api(page, "GET", "/assistant/kill-switch");
    expect(sw.status(), "GET /assistant/kill-switch").toBe(200);
    expect(typeof ((await sw.json()) as { ai_enabled: unknown }).ai_enabled).toBe("boolean");

    const usage = await api(page, "GET", "/assistant/usage");
    expect(usage.status(), "GET /assistant/usage").toBe(200);
  });

  test("switching AI off needs a reason", async ({ page }) => {
    await signInAs(page, "admin", "/inbox");
    const res = await api(page, "POST", "/assistant/kill-switch", { ai_enabled: false });
    expect(res.status(), "no reason is a validation problem, and nothing changes").toBe(422);
  });

  test("front desk cannot read or change the assistant settings", async ({ page }) => {
    await signInAs(page, "receptionist", "/inbox");
    expect((await api(page, "GET", "/assistant/settings")).status()).toBe(403);
    const off = await api(page, "POST", "/assistant/kill-switch", { ai_enabled: false, reason: "e2e check" });
    expect(off.status(), "only the chain admin switches AI").toBe(403);
  });

  test("Suggest reply fills the reply box with a draft and sends nothing", async ({ page }) => {
    const sent: string[] = [];
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (request.method() === "POST" && /^\/api\/v1\/conversations\/[^/]+\/messages$/.test(path)) sent.push(path);
    });
    await signInAs(page, "receptionist", "/inbox");
    const inbox = await api(page, "GET", "/inbox?status=claimed&mine=true");
    const items = ((await inbox.json()) as { items: { id: string }[] }).items;
    test.skip(items.length === 0, "needs a chat this receptionist has claimed");
    await page.goto(`/inbox/${items[0].id}`);
    await page.getByRole("button", { name: "Suggest reply" }).click();
    const box = page.getByLabel("Your reply");
    const notice = page.getByText("The assistant is switched off for your hospital");
    await expect(box.or(notice)).toBeVisible();
    if (!(await notice.isVisible())) {
      await expect(box).not.toHaveValue("");
      await expect(page.getByText("This is a suggested draft.")).toBeVisible();
    }
    expect(sent, "a suggestion is never sent by itself").toEqual([]);
  });
});
