import { messagesFor } from "@slotsense/i18n/messages";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { usePathname } from "next/navigation";
import { describe, expect, it, vi } from "vitest";

import { Crash, CrashTextProvider } from "@/components/crash";
import { LanguageSwitch } from "@/components/language-switch";
import { UnavailablePage, UnknownSitePage } from "@/components/no-hospital";
import { HospitalShell } from "@/components/shell";

import { SUNRISE_TENANT } from "./api-server";

// The router is the browser's: without it there is no path to read.
vi.mock("next/navigation", () => ({ usePathname: vi.fn(() => "/") }));

const en = messagesFor("en");
const hi = messagesFor("hi");
const hrefOf = (name: string) => screen.getByRole("link", { name }).getAttribute("href");

describe("LanguageSwitch", () => {
  it.each([
    ["/", "/en", "/hi"],
    ["/hi", "/en", "/hi"],
    ["/en/d/AbC123", "/en/d/AbC123", "/hi/d/AbC123"],
  ])("leads from %s to the same page in each language", (pathname, english, hindi) => {
    vi.mocked(usePathname).mockReturnValue(pathname);
    render(<LanguageSwitch locale="hi" label="भाषा" />);
    const links = within(screen.getByRole("navigation", { name: "भाषा" })).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([english, hindi]);
    expect(links.map((link) => [link.textContent, link.lang, link.getAttribute("aria-current")])).toEqual([
      ["English", "en", null],
      ["हिन्दी", "hi", "true"],
    ]);
  });
});

describe("HospitalShell", () => {
  const shell = (props: Partial<React.ComponentProps<typeof HospitalShell>>) =>
    render(
      <HospitalShell tenant={SUNRISE_TENANT} locale="en" messages={en} {...props}>
        <h1>Page</h1>
      </HospitalShell>,
    );

  it("has one of each landmark and a skip link to the main area", () => {
    shell({});
    for (const role of ["banner", "main", "contentinfo", "navigation"]) expect(screen.getAllByRole(role)).toHaveLength(1);
    expect(hrefOf("Skip to the main content")).toBe(`#${screen.getByRole("main").id}`);
    expect(hrefOf("Sunrise Hospitals")).toBe("/en");
  });

  it("calls the hospital from the footer", () => {
    shell({ locale: "hi", messages: hi });
    expect(hrefOf("+91 22 5550 0100")).toBe("tel:+912255500100");
    expect(screen.getByRole("contentinfo").textContent).toContain("मदद चाहिए? रिसेप्शन पर फ़ोन करें+91 22 5550 0100");
  });

  it("shows a number that cannot be dialled as text", () => {
    shell({ tenant: { ...SUNRISE_TENANT, phone: "5550 0100 / 0200" } });
    const footer = screen.getByRole("contentinfo");
    expect(footer.textContent).toContain("5550 0100 / 0200");
    expect(within(footer).queryByRole("link")).toBeNull();
  });

  it("does not offer to call a hospital without a number", () => {
    shell({ tenant: { ...SUNRISE_TENANT, phone: "" } });
    expect(screen.getByRole("contentinfo").textContent).toBe("Powered by SlotSense AI");
  });
});

describe("pages without a hospital", () => {
  it("say in the visitor's language what the API's problem code means, with the support reference", () => {
    render(<UnavailablePage locale="hi" messages={hi} code="RATE_LIMITED" reference="req-42" />);
    const { textContent } = screen.getByRole("main");
    expect(textContent).toContain("बहुत ज़्यादा बार कोशिश हुई है। एक मिनट रुककर फिर कोशिश करें।");
    expect(textContent).toContain("सहायता कोड: req-42");
    // This page again. Testing Library has no link role for an empty address; shell.spec.ts follows it in a browser.
    expect(screen.getByText("फिर कोशिश करें").closest("a")?.getAttribute("href")).toBe("");
  });

  it("name no hospital and no number", () => {
    render(<UnknownSitePage locale="en" messages={en} />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("We couldn't find a hospital at this address");
    expect(screen.getByRole("banner").textContent).toContain("SlotSense");
    expect(screen.queryByText(/Call the front desk/)).toBeNull();
  });
});

describe("Crash", () => {
  it("announces the failure in the visitor's language and tries again", () => {
    const retry = vi.fn();
    render(
      <CrashTextProvider value={hi.patient.crash}>
        <Crash error={new Error("secret detail")} retry={retry} />
      </CrashTextProvider>,
    );
    expect(screen.getByRole("alert").textContent).toContain("इस पेज पर कुछ गड़बड़ हो गई");
    expect(screen.getByRole("alert").textContent).not.toContain("secret detail");
    fireEvent.click(screen.getByRole("button", { name: "फिर कोशिश करें" }));
    expect(retry).toHaveBeenCalledOnce();
  });
});
