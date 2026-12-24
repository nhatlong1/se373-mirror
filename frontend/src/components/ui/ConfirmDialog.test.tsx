import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConfirmDialog } from "./ConfirmDialog";

describe("ConfirmDialog", () => {
  it("renders nothing when closed", () => {
    render(
      <ConfirmDialog
        isOpen={false}
        title="Xóa tài liệu"
        description="Hành động này không thể hoàn tác."
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
      />
    );

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("renders role='alertdialog', aria-modal='true', locks body scroll, and triggers confirm/cancel in standard mode", () => {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();

    const { unmount } = render(
      <ConfirmDialog
        isOpen
        title="Thu hồi tài liệu"
        description="Tài liệu sẽ bị gỡ khỏi kết quả tìm kiếm."
        impact="Khách hàng sẽ không nhận được trích dẫn từ tài liệu này."
        confirmLabel="Thu hồi"
        cancelLabel="Giữ lại"
        onConfirm={onConfirm}
        onCancel={onCancel}
      />
    );

    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveAttribute("aria-labelledby");
    expect(dialog).toHaveAttribute("aria-describedby");
    expect(document.body.style.overflow).toBe("hidden");

    expect(screen.getByText("Thu hồi tài liệu")).toBeInTheDocument();
    expect(screen.getByText("Tài liệu sẽ bị gỡ khỏi kết quả tìm kiếm.")).toBeInTheDocument();
    expect(
      screen.getByText("Khách hàng sẽ không nhận được trích dẫn từ tài liệu này.")
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Thu hồi" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Giữ lại" }));
    expect(onCancel).toHaveBeenCalledTimes(1);

    unmount();
    expect(document.body.style.overflow).toBe("");
  });

  it("dismisses on Escape key when not busy and blocks Escape while busy", () => {
    const onCancel = vi.fn();
    const { rerender } = render(
      <ConfirmDialog
        isOpen
        title="Ngắt kết nối"
        description="Ngắt kết nối ngay?"
        onConfirm={vi.fn()}
        onCancel={onCancel}
      />
    );

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onCancel).toHaveBeenCalledTimes(1);

    onCancel.mockClear();
    rerender(
      <ConfirmDialog
        isOpen
        busy
        busyLabel="Đang ngắt..."
        title="Ngắt kết nối"
        description="Ngắt kết nối ngay?"
        onConfirm={vi.fn()}
        onCancel={onCancel}
      />
    );

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onCancel).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Đang ngắt..." })).toBeDisabled();
  });

  it("requires exact typed slug match in typed-slug mode before enabling confirm", () => {
    const onConfirm = vi.fn();
    render(
      <ConfirmDialog
        isOpen
        title="Xóa doanh nghiệp"
        description="Xóa vĩnh viễn toàn bộ dữ liệu."
        requireTypedMatch="moc-mien-florist"
        typedMatchLabel="Xác nhận mã doanh nghiệp cần xóa"
        confirmLabel="Xác nhận xóa vĩnh viễn"
        onConfirm={onConfirm}
        onCancel={vi.fn()}
      />
    );

    const input = screen.getByLabelText("Xác nhận mã doanh nghiệp cần xóa");
    const confirmBtn = screen.getByRole("button", { name: "Xác nhận xóa vĩnh viễn" });

    expect(confirmBtn).toBeDisabled();

    fireEvent.change(input, { target: { value: "moc-mien" } });
    expect(confirmBtn).toBeDisabled();

    fireEvent.change(input, { target: { value: "MOC-MIEN-FLORIST" } });
    expect(confirmBtn).toBeDisabled();

    fireEvent.change(input, { target: { value: "moc-mien-florist" } });
    expect(confirmBtn).toBeEnabled();

    fireEvent.click(confirmBtn);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});
