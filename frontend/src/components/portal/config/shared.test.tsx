import React from "react";
import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConnectionCheck } from "@/types/portalConfig";
import {
  ConnectionCheckBanner,
  ConnectionCheckList,
  ErrorRetryState,
  Field,
  FieldGroup,
  usePanelAction,
} from "./shared";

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

describe("ConnectionCheckList & ConnectionCheckBanner", () => {
  const sampleChecks: ConnectionCheck[] = [
    { key: "token", label: "Mã truy cập hợp lệ", ok: true, detail: "" },
    {
      key: "webhook",
      label: "Webhook phản hồi",
      ok: false,
      detail: "HTTP 502 từ https://api.example.com/webhooks/messenger/very-long-endpoint",
    },
  ];

  it("renders ConnectionCheckList items with StatusPill, min-w-0 text wrapper, and optional detail", () => {
    render(<ConnectionCheckList checks={sampleChecks} />);

    expect(screen.getByText("Đạt")).toBeInTheDocument();
    expect(screen.getByText("Không đạt")).toBeInTheDocument();
    expect(screen.getByText("Mã truy cập hợp lệ")).toBeInTheDocument();

    const detail = screen.getByText("HTTP 502 từ https://api.example.com/webhooks/messenger/very-long-endpoint");
    expect(detail).toHaveClass("break-all");
    expect(detail.parentElement).toHaveClass("min-w-0");
  });

  it("renders ConnectionCheckBanner with success tone, optional meta, and check details", () => {
    render(
      <ConnectionCheckBanner
        ok={true}
        heading="✓ Kết nối hợp lệ"
        meta={<span>Lúc 10:00</span>}
        checks={[sampleChecks[0]]}
      />
    );

    const status = screen.getByRole("status");
    expect(status).toHaveClass("border-accent/25", "bg-accent-soft");
    expect(status).toHaveTextContent("✓ Kết nối hợp lệ");
    expect(status).toHaveTextContent("Lúc 10:00");
    expect(status).toHaveTextContent("Mã truy cập hợp lệ");
  });

  it("renders ConnectionCheckBanner with error tone and no meta row when meta is omitted", () => {
    render(
      <ConnectionCheckBanner
        ok={false}
        heading="✕ Chưa kết nối được"
        checks={sampleChecks}
      />
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveClass("border-status-urgent/25", "bg-status-urgent/[0.06]");
    expect(alert).toHaveTextContent("✕ Chưa kết nối được");
    expect(alert).toHaveTextContent("Webhook phản hồi");
    expect(alert).toHaveTextContent("HTTP 502 từ https://api.example.com/webhooks/messenger/very-long-endpoint");
  });
});

describe("usePanelAction", () => {
  it("tracks busy state while running, clears prior notice, and returns true on success", async () => {
    let resolveFn!: () => void;
    const pending = new Promise<void>((resolve) => {
      resolveFn = resolve;
    });

    const { result } = renderHook(() => usePanelAction());

    act(() => {
      result.current.setNotice({ kind: "info", text: "Thông báo cũ" });
    });
    expect(result.current.notice).toEqual({ kind: "info", text: "Thông báo cũ" });

    let runPromise!: Promise<boolean>;
    act(() => {
      runPromise = result.current.run("save", () => pending);
    });

    expect(result.current.busy).toBe("save");
    expect(result.current.notice).toBeNull();

    await act(async () => {
      resolveFn();
      const ok = await runPromise;
      expect(ok).toBe(true);
    });

    expect(result.current.busy).toBeNull();
  });

  it("captures thrown errors into an error notice, clears busy, and returns false", async () => {
    const { result } = renderHook(() => usePanelAction());

    let ok = true;
    await act(async () => {
      ok = await result.current.run("check", async () => {
        throw new Error("Không thể kết nối máy chủ");
      });
    });

    expect(ok).toBe(false);
    expect(result.current.busy).toBeNull();
    expect(result.current.notice).toEqual({ kind: "error", text: "Không thể kết nối máy chủ" });

    await act(async () => {
      ok = await result.current.run("check", async () => {
        throw "Lỗi dạng chuỗi";
      });
    });

    expect(ok).toBe(false);
    expect(result.current.busy).toBeNull();
    expect(result.current.notice).toEqual({ kind: "error", text: "Lỗi dạng chuỗi" });
  });
});
