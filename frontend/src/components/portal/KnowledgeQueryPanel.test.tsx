import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { KnowledgeQueryPanel } from "./KnowledgeQueryPanel";

describe("KnowledgeQueryPanel", () => {
  it("exposes aria-expanded on the advanced options disclosure button", () => {
    render(<KnowledgeQueryPanel workspaceId="ws-1" />);

    const panelToggle = screen.getByRole("button", { name: /Kiểm thử truy xuất/i });
    expect(panelToggle).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(panelToggle);
    expect(panelToggle).toHaveAttribute("aria-expanded", "true");

    const advancedToggle = screen.getByRole("button", { name: /Tuỳ chọn nâng cao/i });
    expect(advancedToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByLabelText("Prefetch limit")).not.toBeInTheDocument();

    fireEvent.click(advancedToggle);
    expect(advancedToggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByLabelText("Prefetch limit")).toBeInTheDocument();

    fireEvent.click(advancedToggle);
    expect(advancedToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByLabelText("Prefetch limit")).not.toBeInTheDocument();

    const thresholdToggle = screen.getByRole("checkbox", {
      name: "Bật ngưỡng relevance tùy chỉnh",
    });
    expect(thresholdToggle).not.toBeChecked();
  });
});
