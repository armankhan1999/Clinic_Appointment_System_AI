import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { BrandWordmark } from "@slotsense/ui/brand-mark";

afterEach(cleanup);

describe("BrandWordmark", () => {
  it("is read as the product name with its space, in both tones", () => {
    render(
      <>
        <a href="/">
          <BrandWordmark />
        </a>
        <h2>
          <BrandWordmark tone="dark" />
        </h2>
      </>,
    );
    expect(screen.getByRole("link", { name: "SlotSense AI" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "SlotSense AI" })).toBeTruthy();
  });
});
