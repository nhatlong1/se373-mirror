import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { DashboardData } from "@/types/portalConfig";
import { DailyChart } from "./DashboardPanel";

const SAMPLE_SERIES: DashboardData["series"] = [
  { date: "2026-12-20", runs: 12, conversations: 5, cost_usd: 0.042 },
  { date: "2026-12-21", runs: 28, conversations: 11, cost_usd: 0.115 },
  { date: "2026-12-22", runs: 0, conversations: 0, cost_usd: 0 },
];

describe("DailyChart accessibility (WCAG 2.2 SC 4.1.2 & SC 1.4.13)", () => {
  it("renders each bar as a native button with a descriptive aria-label and visible focus styling", () => {
    render(<DailyChart series={SAMPLE_SERIES} />);

    const bar1 = screen.getByRole("button", { name: /2026-12-20: 12 lượt, 5 hội thoại/i });
    const bar2 = screen.getByRole("button", { name: /2026-12-21: 28 lượt, 11 hội thoại/i });
    const bar3 = screen.getByRole("button", { name: /2026-12-22: 0 lượt, 0 hội thoại/i });

    for (const bar of [bar1, bar2, bar3]) {
      expect(bar.tagName).toBe("BUTTON");
      expect(bar).toHaveAttribute("type", "button");
      expect(bar.className).toContain("bizcare-focus-inset");
    }
  });

  it("links the active bar to a hoverable role='tooltip' via aria-describedby without pointer-events-none", () => {
    render(<DailyChart series={SAMPLE_SERIES} />);

    const bar1 = screen.getByRole("button", { name: /2026-12-20: 12 lượt/i });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(bar1).not.toHaveAttribute("aria-describedby");

    fireEvent.mouseEnter(bar1);

    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("2026-12-20");
    expect(tooltip).toHaveTextContent("12 lượt");
    expect(tooltip.className).not.toContain("pointer-events-none");
    expect(tooltip.id).toBeTruthy();
    expect(bar1).toHaveAttribute("aria-describedby", tooltip.id);

    // Moving the pointer from the bar onto the tooltip keeps the tooltip open
    fireEvent.mouseLeave(bar1, { relatedTarget: tooltip });
    fireEvent.mouseEnter(tooltip);
    expect(screen.getByRole("tooltip")).toBeInTheDocument();

    // Leaving the plot container closes the hover tooltip
    fireEvent.mouseLeave(tooltip.parentElement as HTMLElement, { relatedTarget: document.body });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("dismisses the tooltip on Escape without moving keyboard focus, and re-shows on focusing another bar", () => {
    render(<DailyChart series={SAMPLE_SERIES} />);

    const bar1 = screen.getByRole("button", { name: /2026-12-20: 12 lượt/i });
    const bar2 = screen.getByRole("button", { name: /2026-12-21: 28 lượt/i });

    act(() => {
      bar1.focus();
    });
    expect(bar1).toHaveFocus();
    expect(screen.getByRole("tooltip")).toHaveTextContent("2026-12-20");

    // Pressing Escape hides the tooltip while keeping keyboard focus on bar1
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(bar1).toHaveFocus();
    expect(bar1).not.toHaveAttribute("aria-describedby");

    // Moving focus to another bar shows the tooltip again for the new bar
    act(() => {
      bar2.focus();
    });
    expect(bar2).toHaveFocus();
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("2026-12-21");
    expect(bar2).toHaveAttribute("aria-describedby", tooltip.id);
  });
});
