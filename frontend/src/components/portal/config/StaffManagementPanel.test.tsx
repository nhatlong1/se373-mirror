import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { StaffManagementPanel } from "./StaffManagementPanel";

const sampleMember = {
  user_id: "u-1",
  workspace_id: "ws-1",
  username: "staff_lan",
  email: "lan@example.com",
  full_name: "Lan Nguyen",
  role: "staff" as const,
  is_active: true,
  created_at: "2026-01-01T00:00:00Z",
};

describe("StaffManagementPanel", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("exposes aria-expanded on password reset and opens ConfirmDialog for staff lock and removal", async () => {
    vi.spyOn(portalConfigService, "listStaff").mockResolvedValue({
      workspace_id: "ws-1",
      staff: [sampleMember],
    });
    const updateStaff = vi.spyOn(portalConfigService, "updateStaff").mockResolvedValue({
      ...sampleMember,
      is_active: false,
    });
    const removeStaff = vi.spyOn(portalConfigService, "removeStaff").mockResolvedValue({
      status: "deleted",
      user_id: "u-1",
      workspace_id: "ws-1",
    });

    render(<StaffManagementPanel workspaceId="ws-1" />);

    const resetBtn = await screen.findByRole("button", { name: /Đổi mật khẩu/i });
    const lockBtn = screen.getByRole("button", { name: /^Khóa$/i });
    const removeBtn = screen.getByRole("button", { name: /Gỡ/i });

    expect(resetBtn).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(resetBtn);
    expect(resetBtn).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByLabelText("Mật khẩu tạm mới cho staff_lan")).toBeInTheDocument();

    // Clicking lock opens ConfirmDialog instead of calling updateStaff immediately
    fireEvent.click(lockBtn);
    expect(updateStaff).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(screen.getByText("Khóa tài khoản nhân viên?")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Khóa tài khoản" }));
    await waitFor(() =>
      expect(updateStaff).toHaveBeenCalledWith("ws-1", "u-1", { is_active: false })
    );

    // Clicking remove opens ConfirmDialog
    fireEvent.click(removeBtn);
    expect(removeStaff).not.toHaveBeenCalled();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(screen.getByText("Gỡ nhân viên khỏi doanh nghiệp?")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Xác nhận gỡ" }));
    await waitFor(() => expect(removeStaff).toHaveBeenCalledWith("ws-1", "u-1"));
  });
});
