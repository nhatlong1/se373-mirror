import React, { useState } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SlideDrawer } from "./SlideDrawer";

function DrawerHarness() {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button type="button" onClick={() => setOpen(true)}>
        Open drawer
      </button>
      <SlideDrawer isOpen={open} onClose={() => setOpen(false)} title="Chi tiết tài liệu">
        <button type="button">Drawer action</button>
      </SlideDrawer>
    </div>
  );
}

describe("SlideDrawer", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("wires aria-labelledby to its heading, traps focus, closes on Escape, and restores focus after exit transition", () => {
    render(<DrawerHarness />);
    const trigger = screen.getByRole("button", { name: "Open drawer" });
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Chi tiết tài liệu" });
    const heading = screen.getByRole("heading", { name: "Chi tiết tài liệu" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).not.toHaveAttribute("aria-label");
    expect(dialog.getAttribute("aria-labelledby")).toBe(heading.id);

    const closeBtn = screen.getByRole("button", { name: "Đóng" });
    const actionBtn = screen.getByRole("button", { name: "Drawer action" });
    expect(document.activeElement).toBe(closeBtn);

    // Tab wraps between close button and drawer action
    fireEvent.keyDown(closeBtn, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(actionBtn);
    fireEvent.keyDown(actionBtn, { key: "Tab" });
    expect(document.activeElement).toBe(closeBtn);

    // Escape starts exit transition; focus is restored once exit finishes and unmounts
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog", { name: "Chi tiết tài liệu" })).toBeInTheDocument();

    act(() => {
      vi.advanceTimersByTime(260);
    });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });
});
