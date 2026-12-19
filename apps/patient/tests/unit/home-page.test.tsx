import { messagesFor } from "@slotsense/i18n/messages";
import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import HomePage from "@/app/[lang]/(home)/page";
import HomeLoading from "@/app/[lang]/(home)/loading";
import { hospitalContext, pageContext } from "@/lib/page-context";
import type { Tenant } from "@/lib/site";

import { OPEN_SITE, SUNRISE_TENANT } from "./api-server";

// It reads the request, which only exists in a running server; the end-to-end tests cover it.
vi.mock("@/lib/page-context", () => ({ hospitalContext: vi.fn(), pageContext: vi.fn() }));

const hi = { locale: "hi", messages: messagesFor("hi") } as const;

async function show(tenant: Partial<Tenant> = {}) {
  vi.mocked(hospitalContext).mockResolvedValue({ tenant: { ...SUNRISE_TENANT, ...tenant }, ...hi });
  return render(await HomePage()).container;
}

it("shows the hospital's details, and offers the call that books an appointment", async () => {
  const page = await show();
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Sunrise Hospitals");
  expect(screen.getByRole("region", { name: hi.messages.patient.home.intro })).toBeDefined();
  const call = screen.getByRole("link");
  expect([call.textContent, call.getAttribute("href")]).toEqual(["फ़ोन करें+91 22 5550 0100", "tel:+912255500100"]);
  expect(page.textContent).toContain("रिसेप्शन का समयMon to Sat, 8 am to 8 pm");
  expect(page.textContent).toContain("पता1 Hill Road, Mumbai");
});

it("marks the hospital's own text with its language, which is not always the page's", async () => {
  await show({ address: "1 हिल रोड, मुंबई" });
  expect(screen.getByRole("heading", { level: 1 }).lang).toBe("en");
  expect(screen.getAllByRole("definition").map(({ lang }) => lang)).toEqual(["en", "hi"]);
});

it("shows a number it cannot dial as text", async () => {
  const page = await show({ phone: "5550 0100 / 0200" });
  expect(page.textContent).toContain("5550 0100 / 0200");
  expect(screen.queryByRole("link")).toBeNull();
});

it("leaves out what the hospital has not filled in, and never asks to call a number that is not there", async () => {
  const page = await show({ phone: "", address: "", front_desk_hours: "" });
  expect(page.textContent).toBe(`Sunrise Hospitals${hi.messages.patient.home.noPhone}`);
});

it("says that the page is loading", async () => {
  vi.mocked(pageContext).mockResolvedValue({ site: OPEN_SITE, ...hi });
  render(await HomeLoading());
  expect(screen.getByRole("status").textContent).toBe("पेज खुल रहा है");
});
