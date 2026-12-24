import React, { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SupportTicketModal } from "./SupportTicketModal";

function SupportModalHarness() {
  const [open, setOpen] = useState(false);
  return (
    <div className="relative">
      <button type="button" onClick={() => setOpen(true)}>
        Mở biểu mẫu hỗ trợ
      </button>
      <SupportTicketModal
        isOpen={open}
        onClose={() => setOpen(false)}
        workspaceId="ws-demo"
        sessionId="sess-1"
        onTicketCreated={vi.fn()}
      />
    </div>
  );
}

describe("SupportTicketModal", () => {
  it("exposes dialog semantics, traps focus, closes on Escape, and restores focus to trigger", () => {
    render(<SupportModalHarness />);
    const trigger = screen.getByRole("button", { name: "Mở biểu mẫu hỗ trợ" });
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Gặp nhân viên" });
    const heading = screen.getByRole("heading", { name: "Gặp nhân viên" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog.getAttribute("aria-labelledby")).toBe(heading.id);
    expect(dialog.className).toContain("absolute");

    const closeBtn = screen.getByRole("button", { name: "Đóng biểu mẫu" });
    const submitBtn = screen.getByRole("button", { name: "Gửi yêu cầu" });
    expect(document.activeElement).toBe(closeBtn);

    // Shift+Tab from first control wraps to submit button
    fireEvent.keyDown(closeBtn, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(submitBtn);

    // Tab from last control wraps back to close button
    fireEvent.keyDown(submitBtn, { key: "Tab" });
    expect(document.activeElement).toBe(closeBtn);

    // Escape closes dialog and restores focus
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);
  });
});
