import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { WidgetEmbedPanel } from "./WidgetEmbedPanel";

describe("WidgetEmbedPanel accessibility", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("exposes programmatic labels for domain inputs and links domainError via role=alert, aria-invalid, and aria-describedby", async () => {
    vi.spyOn(portalConfigService, "getWidget").mockResolvedValue({
      workspace_id: "ws-1",
      public_key: "pk_test_123",
      allowed_domains: ["example.com"],
    });

    render(<WidgetEmbedPanel workspaceId="ws-1" />);

    const domainInput = await screen.findByLabelText("Thêm tên miền được phép nhúng");
    const testDomainInput = screen.getByLabelText("Kiểm tra một tên miền");

    expect(domainInput.id).toBeTruthy();
    expect(testDomainInput.id).toBeTruthy();
    expect(domainInput).not.toHaveAttribute("aria-invalid");

    // Submit invalid domain with wildcard '*'
    fireEvent.change(domainInput, { target: { value: "*.example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "+ Thêm" }));

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/Chỉ gồm a-z/);
    expect(domainInput).toHaveAttribute("aria-invalid", "true");
    expect(domainInput).toHaveAttribute("aria-describedby", alert.id);
  });

  it("renders ErrorRetryState when getWidget fails and reloads on retry", async () => {
    const getWidget = vi
      .spyOn(portalConfigService, "getWidget")
      .mockRejectedValueOnce(new Error("Lỗi tải cấu hình widget"))
      .mockResolvedValueOnce({
        workspace_id: "ws-1",
        public_key: "pk_test_123",
        allowed_domains: ["example.com"],
      });

    render(<WidgetEmbedPanel workspaceId="ws-1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Lỗi tải cấu hình widget");
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }));

    expect(await screen.findByLabelText("Thêm tên miền được phép nhúng")).toBeInTheDocument();
    expect(getWidget).toHaveBeenCalledTimes(2);
  });

  it("disables the domain test button while pending and surfaces network errors cleanly", async () => {
    vi.spyOn(portalConfigService, "getWidget").mockResolvedValue({
      workspace_id: "ws-1",
      public_key: "pk_test_123",
      allowed_domains: ["example.com"],
    });

    let rejectCheck!: (err: Error) => void;
    const pendingCheck = new Promise<{ allowed: boolean; detail: string }>((_resolve, reject) => {
      rejectCheck = reject;
    });
    vi.spyOn(portalConfigService, "checkWidgetDomain").mockReturnValueOnce(pendingCheck);

    render(<WidgetEmbedPanel workspaceId="ws-1" />);

    const testDomainInput = await screen.findByLabelText("Kiểm tra một tên miền");
    fireEvent.change(testDomainInput, { target: { value: "example.com" } });

    const testBtn = screen.getByRole("button", { name: "Kiểm tra" });
    fireEvent.click(testBtn);

    const pendingBtn = screen.getByRole("button", { name: "Đang kiểm tra..." });
    expect(pendingBtn).toBeDisabled();

    rejectCheck(new Error("Không thể kết nối máy chủ kiểm tra"));

    expect(await screen.findByRole("alert")).toHaveTextContent("Không thể kết nối máy chủ kiểm tra");
    expect(screen.getByRole("button", { name: "Kiểm tra" })).not.toBeDisabled();
  });
});
