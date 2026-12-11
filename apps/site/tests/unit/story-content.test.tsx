import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DayRail } from "@/components/day-rail";
import { StoryContent } from "@/components/story-content";
import { CHAPTERS } from "@/lib/story";

const env = { appUrl: "https://app.example.test", contactEmail: "demo@example.test" };

function renderStory() {
  return render(
    <>
      <DayRail />
      <main>
        <StoryContent env={env} />
      </main>
    </>,
  );
}

describe("StoryContent", () => {
  it("renders every chapter in order, each labelled by its own heading", () => {
    const { container } = renderStory();
    const sections = Array.from(container.querySelectorAll("section[data-chapter]"));
    expect(sections.map((s) => s.id)).toEqual(CHAPTERS.map((c) => c.id));
    for (const section of sections) {
      const heading = container.querySelector(`#${section.getAttribute("aria-labelledby")}`);
      expect(heading, `heading for ${section.id}`).not.toBeNull();
      expect(heading?.textContent?.trim()).not.toBe("");
    }
  });

  it("has exactly one h1", () => {
    renderStory();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("labels each capability as Live or Roadmap and nothing else", () => {
    const { container } = renderStory();
    const labels = Array.from(container.querySelectorAll("[data-status]"));
    expect(labels.length).toBeGreaterThan(10);
    for (const label of labels) {
      expect(["Live", "Roadmap"]).toContain(label.textContent);
    }
  });

  it("marks multi-hospital tenancy as Roadmap, since today it runs one clinic per installation", () => {
    renderStory();
    const platform = screen.getByRole("region", { name: "Built to grow from one clinic to a hospital chain" });
    expect(within(platform).getByText(/runs one clinic per installation/)).toBeTruthy();
    expect(within(platform).getByText("Multi-hospital and branch administration").nextElementSibling?.textContent).toBe(
      "Roadmap",
    );
  });

  it("links sign-in and demo requests to the configured app URL and email", () => {
    renderStory();
    for (const link of screen.getAllByRole("link", { name: "Staff sign in" })) {
      expect(link.getAttribute("href")).toBe("https://app.example.test/login");
    }
    const demo = screen.getAllByRole("link", { name: /Book a demo/ });
    expect(demo.length).toBeGreaterThan(0);
    for (const link of demo) {
      expect(link.getAttribute("href")).toMatch(/^mailto:demo@example\.test\?subject=SlotSense%20AI%20demo$/);
    }
  });

  it("opens every evidence source in a new tab without leaking the opener", () => {
    renderStory();
    const sources = screen.getAllByRole("link", { name: /^Source:/ });
    expect(sources).toHaveLength(3);
    for (const link of sources) {
      expect(link.getAttribute("href")).toMatch(/^https:\/\//);
      expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    }
  });

  it("hides decorative scenes from assistive technology", () => {
    const { container } = renderStory();
    for (const scene of container.querySelectorAll("[data-scene]")) {
      const hidden = scene.closest("[aria-hidden='true']") ?? scene.querySelector("[aria-hidden='true']");
      expect(hidden, `scene ${scene.getAttribute("data-scene")}`).not.toBeNull();
    }
  });
});

describe("DayRail", () => {
  it("links to every chapter by anchor, so it works without JavaScript", () => {
    renderStory();
    const rail = screen.getByRole("navigation", { name: "The day, chapter by chapter" });
    const hrefs = within(rail)
      .getAllByRole("link")
      .map((a) => a.getAttribute("href"));
    expect(hrefs).toEqual(CHAPTERS.map((c) => `#${c.id}`));
  });
});
