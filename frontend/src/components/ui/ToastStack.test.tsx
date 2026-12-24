import React from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ToastItem, ToastStack } from "./ToastStack";

describe("ToastStack", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders error toasts with role='alert' and non-error toasts with role='status' without an outer aria-live wrapper", () => {
    const toasts: ToastItem[] = [
      { id: "t-err", tone: "error", message: "Lưu thất bại" },
      { id: "t-ok", tone: "success", message: "Đã lưu thành công" },
      { id: "t-info", tone: "info", message: "Đang xử lý yêu cầu" },
      { id: "t-warn", tone: "warning", message: "Kết nối chậm" },
    ];

    const { container } = render(<ToastStack toasts={toasts} onDismiss={vi.fn()} />);

    const stackWrapper = container.firstElementChild;
    expect(stackWrapper).not.toHaveAttribute("aria-live");

    const alertToast = screen.getByRole("alert");
    expect(alertToast).toHaveTextContent("Lưu thất bại");
    expect(alertToast).toHaveAttribute("aria-atomic", "true");

    const statusToasts = screen.getAllByRole("status");
    expect(statusToasts).toHaveLength(3);
    for (const node of statusToasts) {
      expect(node).toHaveAttribute("aria-atomic", "true");
    }
  });

  it("pauses auto-dismiss on pointer hover and resumes from remaining time on mouse leave", () => {
    const onDismiss = vi.fn();
    render(
      <ToastStack
        toasts={[{ id: "t-1", tone: "success", message: "Đã lưu" }]}
        onDismiss={onDismiss}
      />
    );

    const toast = screen.getByRole("status");

    // Advance 2000ms (3000ms remaining)
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(onDismiss).not.toHaveBeenCalled();

    // Hover pauses indefinitely
    fireEvent.mouseEnter(toast);
    act(() => {
      vi.advanceTimersByTime(10000);
    });
    expect(onDismiss).not.toHaveBeenCalled();

    // Leave resumes with ~3000ms remaining
    fireEvent.mouseLeave(toast);
    act(() => {
      vi.advanceTimersByTime(2999);
    });
    expect(onDismiss).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(onDismiss).toHaveBeenCalledWith("t-1");
  });

  it("pauses auto-dismiss when the close button receives keyboard focus and stays paused until both hover and focus leave", () => {
    const onDismiss = vi.fn();
    render(
      <ToastStack
        toasts={[{ id: "t-err", tone: "error", message: "Lỗi máy chủ" }]}
        onDismiss={onDismiss}
      />
    );

    const toast = screen.getByRole("alert");
    const closeBtn = screen.getByRole("button", { name: "Đóng thông báo" });

    // Advance 3000ms of 7000ms (4000ms remaining)
    act(() => {
      vi.advanceTimersByTime(3000);
    });

    // Focus close button + hover toast
    fireEvent.focus(closeBtn);
    fireEvent.mouseEnter(toast);

    act(() => {
      vi.advanceTimersByTime(15000);
    });
    expect(onDismiss).not.toHaveBeenCalled();

    // Mouse leaves, but close button is still focused -> remains paused
    fireEvent.mouseLeave(toast);
    act(() => {
      vi.advanceTimersByTime(10000);
    });
    expect(onDismiss).not.toHaveBeenCalled();

    // Blur leaves toast -> resumes with 4000ms remaining
    fireEvent.blur(closeBtn, { relatedTarget: document.body });
    act(() => {
      vi.advanceTimersByTime(3999);
    });
    expect(onDismiss).not.toHaveBeenCalled();

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(onDismiss).toHaveBeenCalledWith("t-err");
  });

  it("renders the dismiss button with 24x24px minimum target classes and a 14px icon (SC 2.5.8)", () => {
    render(
      <ToastStack
        toasts={[{ id: "t-size", tone: "info", message: "Thông báo kiểm tra" }]}
        onDismiss={vi.fn()}
      />
    );

    const closeBtn = screen.getByRole("button", { name: "Đóng thông báo" });
    expect(closeBtn.className).toContain("min-h-6");
    expect(closeBtn.className).toContain("min-w-6");
    const icon = closeBtn.querySelector("svg");
    expect(icon).not.toBeNull();
    expect(icon?.getAttribute("class")).toContain("h-3.5");
    expect(icon?.getAttribute("class")).toContain("w-3.5");
  });
});
