import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ErrorRetryState, Field, FieldGroup } from "./shared";

describe("portal config Field & FieldGroup", () => {
  it("pairs label htmlFor with control id and links hint via aria-describedby", () => {
    render(
      <Field label="Tên hiển thị" hint="Hiển thị trong khung chat.">
        {(controlProps) => <input {...controlProps} type="text" />}
      </Field>
    );

    const input = screen.getByLabelText("Tên hiển thị");
    const label = screen.getByText("Tên hiển thị");
    const hint = screen.getByText("Hiển thị trong khung chat.");

    expect(label.tagName).toBe("LABEL");
    expect(label).toHaveAttribute("for", input.id);
    expect(input.id).toBeTruthy();
    expect(input).toHaveAttribute("aria-describedby", hint.id);
    expect(input).not.toHaveAttribute("aria-invalid");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("sets aria-invalid and links role=alert error via aria-describedby when error is present", () => {
    render(
      <Field label="Hotline" hint="Số điện thoại hỗ trợ" error="Cần ít nhất 8 chữ số">
        {(controlProps) => <input {...controlProps} type="text" />}
      </Field>
    );

    const input = screen.getByLabelText("Hotline");
    const alert = screen.getByRole("alert");

    expect(alert).toHaveTextContent("Cần ít nhất 8 chữ số");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAttribute("aria-describedby", alert.id);
    expect(screen.queryByText("Số điện thoại hỗ trợ")).not.toBeInTheDocument();
  });

  it("renders FieldGroup with fieldset/legend, linked hint/error, and zero nested labels", () => {
    const { rerender } = render(
      <FieldGroup label="Giờ trực" hint="Chọn khung giờ hoạt động.">
        {({ describedBy, invalid }) => (
          <div>
            <label>
              <input type="checkbox" />
              Bật giờ trực
            </label>
            <input type="time" aria-label="Giờ mở" aria-describedby={describedBy} aria-invalid={invalid} />
          </div>
        )}
      </FieldGroup>
    );

    const group = screen.getByRole("group", { name: "Giờ trực" });
    expect(group.tagName).toBe("FIELDSET");
    const hint = screen.getByText("Chọn khung giờ hoạt động.");
    expect(group).toHaveAttribute("aria-describedby", hint.id);
    expect(group.querySelectorAll("label label")).toHaveLength(0);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    rerender(
      <FieldGroup label="Giờ trực" error="Giờ mở phải trước giờ đóng">
        {({ describedBy, invalid }) => (
          <input type="time" aria-label="Giờ mở" aria-describedby={describedBy} aria-invalid={invalid} />
        )}
      </FieldGroup>
    );

    const alert = screen.getByRole("alert");
    const timeInput = screen.getByLabelText("Giờ mở");
    expect(alert).toHaveTextContent("Giờ mở phải trước giờ đóng");
    expect(timeInput).toHaveAttribute("aria-invalid", "true");
    expect(timeInput).toHaveAttribute("aria-describedby", alert.id);
  });
});

describe("ErrorRetryState", () => {
  it("renders role=alert with optional title, message, and calls onRetry when clicked", () => {
    const onRetry = vi.fn();
    render(
      <ErrorRetryState
        title="Lỗi tải cấu hình"
        message="Mất kết nối máy chủ"
        onRetry={onRetry}
      />
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Lỗi tải cấu hình: Mất kết nối máy chủ");

    const retryBtn = screen.getByRole("button", { name: "Thử lại" });
    expect(retryBtn).not.toBeDisabled();
    fireEvent.click(retryBtn);
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("disables the retry button and shows busy feedback while retrying", () => {
    const onRetry = vi.fn();
    render(
      <ErrorRetryState
        message="Lỗi tạm thời"
        onRetry={onRetry}
        retrying={true}
      />
    );

    const retryBtn = screen.getByRole("button", { name: "Đang thử lại..." });
    expect(retryBtn).toBeDisabled();
    expect(retryBtn).toHaveAttribute("aria-busy", "true");
    fireEvent.click(retryBtn);
    expect(onRetry).not.toHaveBeenCalled();
  });
});
