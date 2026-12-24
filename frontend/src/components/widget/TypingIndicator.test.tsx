import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TypingIndicator } from "./TypingIndicator";

describe("TypingIndicator", () => {
  it("hides decorative bouncing dots from assistive technology while keeping status text visible", () => {
    const { container } = render(<TypingIndicator statusText="Đang tìm kiếm..." />);

    expect(screen.getByText("Đang tìm kiếm")).toBeInTheDocument();

    const typingDots = container.querySelectorAll(".bizcare-typing-dot");
    expect(typingDots).toHaveLength(3);

    const dotWrapper = typingDots[0].parentElement;
    expect(dotWrapper).not.toBeNull();
    expect(dotWrapper).toHaveAttribute("aria-hidden", "true");
  });
});
