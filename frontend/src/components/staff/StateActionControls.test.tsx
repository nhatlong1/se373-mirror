import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { StateActionControls } from "./StateActionControls";

describe("StateActionControls", () => {
  it("blocks illegal transitions and submits the selected legal transition", async () => {
    const onTransition = vi.fn().mockResolvedValue(undefined);
    const { container } = render(
      <StateActionControls currentStatus="open" isSubmitting={false} onTransition={onTransition} />
    );

    const resolveButton = screen.getByRole("button", { name: /Giải quyết/ });
    expect(resolveButton).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: /Tiếp nhận \/ Xử lý/ }));
    fireEvent.change(container.querySelector("textarea") as HTMLTextAreaElement, {
      target: { value: "Đã gọi khách" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Cập nhật tiến độ ticket" }));

    expect(onTransition).toHaveBeenCalledWith("in_progress", "Đã gọi khách", true);
  });

  it("keeps note, selectedTarget, and notifyCustomer when onTransition returns false", async () => {
    const onTransition = vi.fn().mockResolvedValue(false);
    render(
      <StateActionControls currentStatus="open" isSubmitting={false} onTransition={onTransition} />
    );

    const targetButton = screen.getByRole("button", { name: /Tiếp nhận \/ Xử lý/ });
    const noteInput = screen.getByPlaceholderText("Ghi chú chuyển trạng thái (tuỳ chọn)…") as HTMLTextAreaElement;
    const notifyCheckbox = screen.getByRole("checkbox") as HTMLInputElement;

    fireEvent.click(targetButton);
    fireEvent.change(noteInput, { target: { value: "Chờ xác nhận giao lại" } });
    fireEvent.click(notifyCheckbox);
    expect(notifyCheckbox.checked).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Cập nhật tiến độ ticket" }));

    await waitFor(() => {
      expect(onTransition).toHaveBeenCalledWith("in_progress", "Chờ xác nhận giao lại", false);
    });
    expect(noteInput.value).toBe("Chờ xác nhận giao lại");
    expect(targetButton).toHaveAttribute("aria-pressed", "true");
    expect(notifyCheckbox.checked).toBe(false);
  });

  it("resets note and selectedTarget when onTransition returns true", async () => {
    const onTransition = vi.fn().mockResolvedValue(true);
    render(
      <StateActionControls currentStatus="open" isSubmitting={false} onTransition={onTransition} />
    );

    const targetButton = screen.getByRole("button", { name: /Tiếp nhận \/ Xử lý/ });
    const noteInput = screen.getByPlaceholderText("Ghi chú chuyển trạng thái (tuỳ chọn)…") as HTMLTextAreaElement;

    fireEvent.click(targetButton);
    fireEvent.change(noteInput, { target: { value: "Đã tiếp nhận xử lý" } });
    fireEvent.click(screen.getByRole("button", { name: "Cập nhật tiến độ ticket" }));

    await waitFor(() => {
      expect(noteInput.value).toBe("");
      expect(targetButton).toHaveAttribute("aria-pressed", "false");
    });
  });
});
