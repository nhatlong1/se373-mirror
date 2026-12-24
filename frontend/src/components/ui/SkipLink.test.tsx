import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SkipLink } from "./SkipLink";

describe("SkipLink", () => {
  it("renders a visually hidden skip link targeting #main-content by default", () => {
    render(<SkipLink />);

    const link = screen.getByRole("link", { name: "Chuyển đến nội dung chính" });
    expect(link).toHaveAttribute("href", "#main-content");
    expect(link.className).toContain("sr-only");
    expect(link.className).toContain("focus:not-sr-only");
  });

  it("supports custom href and label", () => {
    render(<SkipLink href="#custom" label="Bỏ qua điều hướng" />);

    const link = screen.getByRole("link", { name: "Bỏ qua điều hướng" });
    expect(link).toHaveAttribute("href", "#custom");
  });
});
