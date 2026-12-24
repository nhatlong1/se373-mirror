import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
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
});
