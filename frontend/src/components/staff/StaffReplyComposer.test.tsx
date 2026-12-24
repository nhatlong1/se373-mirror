import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { StaffReplyComposer } from "./StaffReplyComposer";

describe("StaffReplyComposer", () => {
  it("keeps typed message and notifyCustomer state when onReply returns false", async () => {
    const onReply = vi.fn().mockResolvedValue(false);
    render(<StaffReplyComposer currentStatus="open" isSubmitting={false} onReply={onReply} />);

    const textarea = screen.getByPlaceholderText("Nhập nội dung phản hồi gửi khách...") as HTMLTextAreaElement;
    const notifyCheckbox = screen.getByRole("checkbox") as HTMLInputElement;

    fireEvent.change(textarea, { target: { value: "  Em đang kiểm tra đơn hoa ạ  " } });
    fireEvent.click(notifyCheckbox);
    expect(notifyCheckbox.checked).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Gửi phản hồi" }));

    await waitFor(() => {
      expect(onReply).toHaveBeenCalledWith("Em đang kiểm tra đơn hoa ạ", false);
    });
    expect(textarea.value).toBe("  Em đang kiểm tra đơn hoa ạ  ");
    expect(notifyCheckbox.checked).toBe(false);
  });

  it("clears message when onReply returns true", async () => {
    const onReply = vi.fn().mockResolvedValue(true);
    render(<StaffReplyComposer currentStatus="in_progress" isSubmitting={false} onReply={onReply} />);

    const textarea = screen.getByPlaceholderText("Nhập nội dung phản hồi gửi khách...") as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: "Shop đã gửi bù bó mới ạ." } });
    fireEvent.click(screen.getByRole("button", { name: "Gửi phản hồi" }));

    await waitFor(() => {
      expect(onReply).toHaveBeenCalledWith("Shop đã gửi bù bó mới ạ.", true);
      expect(textarea.value).toBe("");
    });
  });

  it("disables submit button while isSubmitting is true", () => {
    const onReply = vi.fn().mockResolvedValue(true);
    render(<StaffReplyComposer currentStatus="open" isSubmitting={true} onReply={onReply} />);

    const textarea = screen.getByPlaceholderText("Nhập nội dung phản hồi gửi khách...") as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: "Đang gửi thử" } });

    const submitButton = screen.getByRole("button", { name: "Đang gửi..." });
    expect(submitButton).toBeDisabled();
    fireEvent.click(submitButton);
    expect(onReply).not.toHaveBeenCalled();
  });
});
