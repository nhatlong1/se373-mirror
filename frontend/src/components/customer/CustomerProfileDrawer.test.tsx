import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CustomerProfileApiError, customerProfileService } from "@/services/customerProfileService";
import { CustomerProfileResponse } from "@/types/customerProfile";
import { CustomerProfileDrawer } from "./CustomerProfileDrawer";

const sampleProfile: CustomerProfileResponse = {
  workspace_id: "moc-mien-florist",
  customer_id: "0912345678",
  full_name: "Nguyễn Văn An",
  salutation: "anh",
  preferred_services: ["Bó hoa hồng Ecuador", "Giao nhanh 2h"],
  ticket_history: ["TCK-MM-10131", "TCK-MM-10142"],
  attributes: {
    preferred_branch: "Chi nhánh Quận 1",
    delivery_notes: "Gọi trước 15 phút",
  },
  created_at: "2026-01-01T08:00:00Z",
  updated_at: "2026-01-05T09:30:00Z",
  last_interaction_at: "2026-01-10T10:15:00Z",
  retention_days: 30,
};

describe("CustomerProfileDrawer", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("fetches and renders all customer profile fields", async () => {
    const getSpy = vi.spyOn(customerProfileService, "getProfile").mockResolvedValue(sampleProfile);

    render(
      <CustomerProfileDrawer
        isOpen={true}
        workspaceId="moc-mien-florist"
        customerId="0912345678"
        onClose={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(getSpy).toHaveBeenCalledWith("moc-mien-florist", "0912345678");
    });

    expect(await screen.findByText("Nguyễn Văn An")).toBeInTheDocument();
    expect(screen.getByText("anh")).toBeInTheDocument();
    expect(screen.getByText("30 ngày")).toBeInTheDocument();
    expect(screen.getByText("Bó hoa hồng Ecuador")).toBeInTheDocument();
    expect(screen.getByText("Giao nhanh 2h")).toBeInTheDocument();
    expect(screen.getByText("TCK-MM-10131")).toBeInTheDocument();
    expect(screen.getByText("TCK-MM-10142")).toBeInTheDocument();
    expect(screen.getByText("preferred_branch")).toBeInTheDocument();
    expect(screen.getByText("Chi nhánh Quận 1")).toBeInTheDocument();
    expect(screen.getByText("delivery_notes")).toBeInTheDocument();
    expect(screen.getByText("Gọi trước 15 phút")).toBeInTheDocument();
    expect(screen.getByText("Tạo lúc")).toBeInTheDocument();
    expect(screen.getByText("Cập nhật lần cuối")).toBeInTheDocument();
    expect(screen.getByText("Tương tác gần nhất")).toBeInTheDocument();
  });

  it("renders a clean not-found or expired state on HTTP 404", async () => {
    vi.spyOn(customerProfileService, "getProfile").mockRejectedValue(
      new CustomerProfileApiError(
        "Customer profile for '0912345678' was not found or has expired.",
        404
      )
    );

    render(
      <CustomerProfileDrawer
        isOpen={true}
        workspaceId="moc-mien-florist"
        customerId="0912345678"
        onClose={vi.fn()}
      />
    );

    expect(
      await screen.findByText("Không tìm thấy hồ sơ hoặc đã hết hạn")
    ).toBeInTheDocument();
    expect(screen.getByText(/chính sách lưu trữ của doanh nghiệp/)).toBeInTheDocument();
  });

  it("renders the backend tenant isolation error message on HTTP 403", async () => {
    const forbiddenMsg =
      "Cross-tenant access forbidden: caller workspace 'iron-viet-fitness' cannot access workspace 'moc-mien-florist'.";
    vi.spyOn(customerProfileService, "getProfile").mockRejectedValue(
      new CustomerProfileApiError(forbiddenMsg, 403)
    );

    render(
      <CustomerProfileDrawer
        isOpen={true}
        workspaceId="moc-mien-florist"
        customerId="0912345678"
        onClose={vi.fn()}
      />
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(forbiddenMsg);
  });

  it("requires two-step confirmation before calling DELETE and displays the returned confirmation message", async () => {
    vi.spyOn(customerProfileService, "getProfile").mockResolvedValue(sampleProfile);
    const deleteResponse = {
      status: "deleted",
      workspace_id: "moc-mien-florist",
      customer_id: "0912345678",
      message:
        "Hồ sơ của khách hàng '0912345678' đã được xóa hoàn toàn khỏi workspace 'moc-mien-florist'.",
    };
    const deleteSpy = vi
      .spyOn(customerProfileService, "deleteProfile")
      .mockResolvedValue(deleteResponse);
    const onDeleted = vi.fn();

    render(
      <CustomerProfileDrawer
        isOpen={true}
        workspaceId="moc-mien-florist"
        customerId="0912345678"
        onClose={vi.fn()}
        onDeleted={onDeleted}
      />
    );

    const deleteTrigger = await screen.findByRole("button", { name: "Xóa hồ sơ" });
    fireEvent.click(deleteTrigger);

    // Step 1 must not call DELETE
    expect(deleteSpy).not.toHaveBeenCalled();
    expect(screen.getByRole("region", { name: "Xác nhận xóa hồ sơ khách hàng" })).toBeInTheDocument();

    // Cancel returns to initial state without calling DELETE
    fireEvent.click(screen.getByRole("button", { name: "Hủy" }));
    expect(deleteSpy).not.toHaveBeenCalled();
    expect(screen.queryByRole("region", { name: "Xác nhận xóa hồ sơ khách hàng" })).not.toBeInTheDocument();

    // Step 1 -> Step 2 confirm calls DELETE and displays server confirmation message
    fireEvent.click(screen.getByRole("button", { name: "Xóa hồ sơ" }));
    fireEvent.click(screen.getByRole("button", { name: "Xác nhận xóa hồ sơ" }));

    await waitFor(() => {
      expect(deleteSpy).toHaveBeenCalledWith("moc-mien-florist", "0912345678");
    });
    expect(await screen.findByText(deleteResponse.message)).toBeInTheDocument();
    expect(onDeleted).toHaveBeenCalledWith(deleteResponse);
  });
});
