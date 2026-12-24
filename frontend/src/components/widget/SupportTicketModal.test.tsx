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

  it("wires explicit htmlFor/id labels on all five controls and links validation alerts via aria-invalid and aria-describedby", () => {
    render(
      <SupportTicketModal
        isOpen
        onClose={vi.fn()}
        workspaceId="ws-demo"
        sessionId="sess-1"
        onTicketCreated={vi.fn()}
      />
    );

    const phone = screen.getByLabelText("Số điện thoại liên hệ *");
    const name = screen.getByLabelText("Họ tên (tùy chọn)");
    const category = screen.getByLabelText("Vấn đề cần hỗ trợ");
    const summary = screen.getByLabelText("Tóm tắt vấn đề *");
    const details = screen.getByLabelText("Chi tiết thêm (tùy chọn)");

    for (const control of [phone, name, category, summary, details]) {
      expect(control.id).toBeTruthy();
      const label = document.querySelector(`label[for="${CSS.escape(control.id)}"]`);
      expect(label).not.toBeNull();
    }
    expect(category.tagName).toBe("SELECT");

    const form = phone.closest("form")!;

    // Invalid phone triggers alert linked to phone input
    fireEvent.change(phone, { target: { value: "123" } });
    fireEvent.submit(form);
    const phoneAlert = screen.getByRole("alert");
    expect(phoneAlert).toHaveTextContent(/Số điện thoại chưa hợp lệ/);
    expect(phone).toHaveAttribute("aria-invalid", "true");
    expect(phone).toHaveAttribute("aria-describedby", phoneAlert.id);
    expect(summary).not.toHaveAttribute("aria-invalid");

    // Valid phone + blank summary triggers alert linked to summary input
    fireEvent.change(phone, { target: { value: "0912345678" } });
    expect(phone).not.toHaveAttribute("aria-invalid");
    fireEvent.change(summary, { target: { value: "   " } });
    fireEvent.submit(form);
    const summaryAlert = screen.getByRole("alert");
    expect(summaryAlert).toHaveTextContent(/mô tả ngắn gọn vấn đề/);
    expect(summary).toHaveAttribute("aria-invalid", "true");
    expect(summary).toHaveAttribute("aria-describedby", summaryAlert.id);
  });
});
