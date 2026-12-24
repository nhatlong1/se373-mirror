import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TechnicalDetailsDisclosure } from "./TechnicalDetailsDisclosure";

describe("TechnicalDetailsDisclosure", () => {
  it("starts collapsed by default, exposes aria-expanded and aria-controls, and toggles on click", () => {
    render(
      <TechnicalDetailsDisclosure>
        <code data-testid="secret-hash">sha256-abcdef123456</code>
      </TechnicalDetailsDisclosure>
    );

    const toggle = screen.getByRole("button", { name: "Chi tiết kỹ thuật" });
    expect(toggle).toHaveAttribute("type", "button");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveAttribute("aria-controls");
    expect(screen.queryByTestId("secret-hash")).not.toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const contentId = toggle.getAttribute("aria-controls")!;
    const region = document.getElementById(contentId);
    expect(region).toBeInTheDocument();
    expect(screen.getByTestId("secret-hash")).toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByTestId("secret-hash")).not.toBeInTheDocument();
  });

  it("supports a custom label", () => {
    render(
      <TechnicalDetailsDisclosure label="Chi tiết kỹ thuật (API)">
        <span>POST /get_order</span>
      </TechnicalDetailsDisclosure>
    );

    expect(screen.getByRole("button", { name: "Chi tiết kỹ thuật (API)" })).toHaveAttribute(
      "aria-expanded",
      "false"
    );
  });
});
