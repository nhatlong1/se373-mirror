import React, { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  SlidingTabs,
  SlidingTabItem,
  getSlidingTabId,
  getSlidingTabPanelId,
} from "./SlidingTabs";

type DemoTab = "overview" | "docs" | "traces";

const TABS: SlidingTabItem<DemoTab>[] = [
  { id: "overview", label: "Tổng quan" },
  { id: "docs", label: "Tài liệu" },
  { id: "traces", label: "Tiến trình" },
];

function TabsHarness({ idPrefix = "demo" }: { idPrefix?: string }) {
  const [active, setActive] = useState<DemoTab>("overview");
  return (
    <div>
      <SlidingTabs<DemoTab>
        tabs={TABS}
        activeId={active}
        onChange={setActive}
        ariaLabel="Điều hướng thử nghiệm"
        idPrefix={idPrefix}
      />
      <div
        role="tabpanel"
        id={getSlidingTabPanelId(idPrefix, active)}
        aria-labelledby={getSlidingTabId(idPrefix, active)}
        tabIndex={0}
      >
        Nội dung {active}
      </div>
    </div>
  );
}

describe("SlidingTabs", () => {
  it("wires id and aria-controls to matching tabpanel attributes and supports arrow keys", () => {
    render(<TabsHarness idPrefix="portal" />);

    const overviewTab = screen.getByRole("tab", { name: "Tổng quan" });
    const docsTab = screen.getByRole("tab", { name: "Tài liệu" });
    const tracesTab = screen.getByRole("tab", { name: "Tiến trình" });

    expect(overviewTab).toHaveAttribute("id", "portal-tab-overview");
    expect(overviewTab).toHaveAttribute("aria-controls", "portal-panel-overview");
    expect(overviewTab).toHaveAttribute("aria-selected", "true");
    expect(overviewTab).toHaveAttribute("tabindex", "0");
    expect(docsTab).toHaveAttribute("tabindex", "-1");

    const panel = screen.getByRole("tabpanel", { name: "Tổng quan" });
    expect(panel).toHaveAttribute("id", "portal-panel-overview");
    expect(panel).toHaveAttribute("aria-labelledby", "portal-tab-overview");
    expect(panel).toHaveAttribute("tabindex", "0");

    const tablist = screen.getByRole("tablist", { name: "Điều hướng thử nghiệm" });
    overviewTab.focus();

    fireEvent.keyDown(tablist, { key: "ArrowRight" });
    expect(docsTab).toHaveFocus();
    expect(docsTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel", { name: "Tài liệu" })).toHaveAttribute(
      "id",
      "portal-panel-docs"
    );

    fireEvent.keyDown(tablist, { key: "End" });
    expect(tracesTab).toHaveFocus();
    expect(screen.getByRole("tabpanel", { name: "Tiến trình" })).toHaveAttribute(
      "id",
      "portal-panel-traces"
    );

    fireEvent.keyDown(tablist, { key: "Home" });
    expect(overviewTab).toHaveFocus();
  });
});
