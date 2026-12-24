import React, { useState } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { chatService } from "@/services/chatService";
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
  beforeEach(() => {
    vi.restoreAllMocks();
  });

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
    expect(phoneAlert).toHaveTextContent(/10 hoặc 11 chữ số/);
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
    expect(summaryAlert).toHaveTextContent(/tối thiểu 5 ký tự/);
    expect(summary).toHaveAttribute("aria-invalid", "true");
    expect(summary).toHaveAttribute("aria-describedby", summaryAlert.id);
  });

  it("uses a tenant-neutral summary placeholder by default and supports custom summaryPlaceholder", () => {
    const { rerender } = render(
      <SupportTicketModal
        isOpen
        onClose={vi.fn()}
        workspaceId="iron-viet-fitness"
        sessionId="sess-1"
        onTicketCreated={vi.fn()}
      />
    );

    const summary = screen.getByLabelText("Tóm tắt vấn đề *");
    expect(summary.getAttribute("placeholder")).not.toMatch(/hoa/i);
    expect(summary.getAttribute("placeholder")).toContain("VD:");

    rerender(
      <SupportTicketModal
        isOpen
        onClose={vi.fn()}
        workspaceId="iron-viet-fitness"
        sessionId="sess-1"
        summaryPlaceholder="VD: Cần đổi lịch tập PT..."
        onTicketCreated={vi.fn()}
      />
    );
    expect(summary).toHaveAttribute("placeholder", "VD: Cần đổi lịch tập PT...");
  });

  it("rejects summaries shorter than 5 trimmed characters", () => {
    const createSpy = vi.spyOn(chatService, "createSupportTicket");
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
    const summary = screen.getByLabelText("Tóm tắt vấn đề *");
    const form = phone.closest("form")!;

    fireEvent.change(phone, { target: { value: "0912345678" } });
    fireEvent.change(summary, { target: { value: "  1234  " } });
    fireEvent.submit(form);

    expect(screen.getByRole("alert")).toHaveTextContent(/tối thiểu 5 ký tự/);
    expect(summary).toHaveAttribute("aria-invalid", "true");
    expect(createSpy).not.toHaveBeenCalled();
  });

  it("allows health_safety and account_data selection, submits 10/11-digit phones, and passes full response to onTicketCreated", async () => {
    const mockResponse = {
      ticket_id: "TCK-101",
      message: "Dạ, yêu cầu hỗ trợ của anh/chị đã được ghi nhận với mã #TCK-101.",
      status: "open",
      created_at: "2026-01-01T00:00:00Z",
    };
    const createSpy = vi.spyOn(chatService, "createSupportTicket").mockResolvedValue(mockResponse);
    const onTicketCreated = vi.fn();
    const onClose = vi.fn();

    render(
      <SupportTicketModal
        isOpen
        onClose={onClose}
        workspaceId="an-nhien-clinic"
        sessionId="sess-1"
        onTicketCreated={onTicketCreated}
      />
    );

    const phone = screen.getByLabelText("Số điện thoại liên hệ *");
    const category = screen.getByLabelText("Vấn đề cần hỗ trợ") as HTMLSelectElement;
    const summary = screen.getByLabelText("Tóm tắt vấn đề *");
    const form = phone.closest("form")!;

    // Verify all 8 backend Category enum values are present
    const optionValues = Array.from(category.options).map((o) => o.value);
    expect(optionValues).toEqual(
      expect.arrayContaining([
        "order_problem",
        "service_problem",
        "health_safety",
        "refund_return",
        "booking_change",
        "billing",
        "account_data",
        "other",
      ])
    );
    expect(optionValues).toHaveLength(8);

    // 11-digit landline / phone starting with 0 + health_safety category
    fireEvent.change(phone, { target: { value: "028 3812 3456" } });
    fireEvent.change(category, { target: { value: "health_safety" } });
    fireEvent.change(summary, { target: { value: "Da bị kích ứng sau liệu trình" } });
    fireEvent.submit(form);

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          workspace_id: "an-nhien-clinic",
          session_id: "sess-1",
          phone: "02838123456",
          category: "health_safety",
          summary: "Da bị kích ứng sau liệu trình",
        })
      );
    });
    expect(onTicketCreated).toHaveBeenCalledWith(mockResponse);

    // 10-digit mobile phone starting with 0 + account_data category
    fireEvent.change(phone, { target: { value: "0912 345 678" } });
    fireEvent.change(category, { target: { value: "account_data" } });
    fireEvent.change(summary, { target: { value: "Cần cập nhật thông tin tài khoản" } });
    fireEvent.submit(form);

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          phone: "0912345678",
          category: "account_data",
          summary: "Cần cập nhật thông tin tài khoản",
        })
      );
    });
  });
});
