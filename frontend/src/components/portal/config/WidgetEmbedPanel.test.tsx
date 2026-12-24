import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { WidgetEmbedPanel } from "./WidgetEmbedPanel";
import { StickySaveBar, UnsavedChangesProvider } from "./unsavedChanges";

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

  it("registers dirty domain changes with the shared guard and resets via StickySaveBar", async () => {
    vi.spyOn(portalConfigService, "getWidget").mockResolvedValue({
      workspace_id: "ws-1",
      public_key: "pk_test_123",
      allowed_domains: ["example.com"],
    });

    render(
      <UnsavedChangesProvider>
        <WidgetEmbedPanel workspaceId="ws-1" />
        <StickySaveBar />
      </UnsavedChangesProvider>
    );

    const domainInput = await screen.findByLabelText("Thêm tên miền được phép nhúng");
    expect(screen.getByRole("button", { name: "Lưu danh sách" })).toBeDisabled();
    expect(screen.queryByRole("region", { name: "Thao tác lưu cấu hình" })).not.toBeInTheDocument();

    fireEvent.change(domainInput, { target: { value: "shop.vn" } });
    fireEvent.click(screen.getByRole("button", { name: "+ Thêm" }));
    expect(screen.getByText("shop.vn")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Thao tác lưu cấu hình" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Khôi phục" }));
    expect(screen.queryByText("shop.vn")).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Thao tác lưu cấu hình" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Lưu danh sách" })).toBeDisabled();
  });

  it("opens ConfirmDialog before rotating the public widget embed key", async () => {
    vi.spyOn(portalConfigService, "getWidget").mockResolvedValue({
      workspace_id: "ws-1",
      public_key: "pk_test_123",
      allowed_domains: ["example.com"],
    });
    const rotateKey = vi.spyOn(portalConfigService, "rotateKey").mockResolvedValue({
      workspace_id: "ws-1",
      public_key: "pk_test_456",
      allowed_domains: ["example.com"],
    });

    render(<WidgetEmbedPanel workspaceId="ws-1" />);

    fireEvent.click(await screen.findByRole("button", { name: "Đổi mã công khai" }));
    expect(rotateKey).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();

    const confirmButtons = screen.getAllByRole("button", { name: "Đổi mã công khai" });
    fireEvent.click(confirmButtons[confirmButtons.length - 1]);

    await waitFor(() => {
      expect(rotateKey).toHaveBeenCalledWith("ws-1");
      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    });
  });
});
