import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FixedTextsPage } from "@/features/settings/translations/fixed-texts";

import { jsonResponse, sessionBody, stubFetch, type StubbedCall } from "./helpers";
import { renderWithProviders } from "./render";

// E10-S05-T06: English and Hindi side by side; a pending text is approved by someone other than its author, and
// the English stands in while the Hindi waits.

const ENGLISH = "Our assistant is resting. Tap 'Talk to staff' and our front desk will reply within the hour.";
const HINDI = "हमारा सहायक अभी आराम कर रहा है।";

const version = (over: Record<string, unknown>) => ({
  id: "t-1",
  text: ENGLISH,
  status: "approved",
  by_you: false,
  created_at: "2026-12-23T09:00:00Z",
  version: 1,
  ...over,
});

const menu = (byYou: boolean) => ({
  key: "menu",
  english: { locale: "en", served: ENGLISH, source: "hospital", approved: version({}), draft: null },
  translation: {
    locale: "hi",
    served: ENGLISH,
    source: "english_stand_in",
    approved: null,
    draft: version({ id: "t-2", text: HINDI, status: "machine_draft", by_you: byYou, version: 3 }),
  },
  stand_in: true,
});

const PERMISSIONS = ["tenant.texts.read", "tenant.texts.write", "tenant.texts.approve"];

function stub(byYou: boolean) {
  return stubFetch((call: StubbedCall) => {
    if (call.url === "/api/v1/auth/me") return jsonResponse(200, { ...sessionBody("admin"), permissions: PERMISSIONS });
    if (call.url === "/api/v1/tenant/texts?locale=hi") return jsonResponse(200, { items: [menu(byYou)] });
    if (call.url === "/api/v1/tenant/texts/t-2/approve") {
      return jsonResponse(200, { item: menu(byYou), machine_drafts: {} }, { ETag: '"3"' });
    }
    throw new Error(`unexpected ${call.method} ${call.url}`);
  });
}

describe("the assistant texts screen", () => {
  it("shows English and Hindi side by side and says the English stands in", async () => {
    stub(false);
    renderWithProviders(<FixedTextsPage />);

    const card = (await screen.findByRole("heading", { name: "When the assistant is not available" })).closest("li");
    expect(card).not.toBeNull();
    const item = within(card as HTMLElement);
    expect(item.getByText(/Patients who write in Hindi get your English text/)).toBeTruthy();
    expect(item.getByRole("heading", { name: "English" })).toBeTruthy();
    expect(item.getByRole("heading", { name: "Hindi" })).toBeTruthy();
    expect(item.getByText(/Pending approval/)).toBeTruthy();
    expect(item.getByText(HINDI)).toBeTruthy();
    expect(screen.getByText("1 text is waiting for approval.").getAttribute("role")).toBe("status");
  });

  it("sends the draft's version when a second person approves it", async () => {
    const { calls } = stub(false);
    renderWithProviders(<FixedTextsPage />);

    fireEvent.click(await screen.findByRole("button", { name: "Approve and use" }));

    await screen.findByText("Text approved");
    const approve = calls.find((call) => call.url.endsWith("/approve"));
    expect(approve?.method).toBe("POST");
    expect(approve?.headers["if-match"]).toBe('"3"');
  });

  it("does not let the author approve their own text", async () => {
    const { calls } = stub(true);
    renderWithProviders(<FixedTextsPage />);

    const approve = await screen.findByRole("button", { name: "Approve and use" });
    expect((approve as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/another staff member must approve it/).getAttribute("role")).toBe("alert");
    expect(calls.some((call) => call.url.endsWith("/approve"))).toBe(false);
  });
});
