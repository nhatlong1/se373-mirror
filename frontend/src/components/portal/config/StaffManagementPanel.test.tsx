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

  it("supports inline staff rename with maxLength=100, trimming, mutual exclusion, and notice feedback", async () => {
    vi.spyOn(portalConfigService, "listStaff").mockResolvedValue({
      workspace_id: "ws-1",
      staff: [sampleMember],
    });
    const updateStaff = vi.spyOn(portalConfigService, "updateStaff").mockResolvedValue({
      ...sampleMember,
      full_name: "Nguyễn Thị Lan",
    });

    render(<StaffManagementPanel workspaceId="ws-1" />);

    const renameBtn = await screen.findByRole("button", { name: /Đổi tên/i });
    const resetBtn = screen.getByRole("button", { name: /Đổi mật khẩu/i });

    expect(renameBtn).toHaveAttribute("aria-expanded", "false");

    // Open password reset first, then open rename -> reset closes (mutually exclusive)
    fireEvent.click(resetBtn);
    expect(resetBtn).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(renameBtn);
    expect(renameBtn).toHaveAttribute("aria-expanded", "true");
    expect(resetBtn).toHaveAttribute("aria-expanded", "false");

    const nameInput = screen.getByLabelText("Họ và tên mới cho staff_lan") as HTMLInputElement;
    expect(nameInput).toHaveValue("Lan Nguyen");
    expect(nameInput).toHaveAttribute("maxLength", "100");

    const saveBtn = screen.getByRole("button", { name: "Lưu tên" });
    // Unchanged value keeps save disabled
    expect(saveBtn).toBeDisabled();

    // Whitespace-only value keeps save disabled
    fireEvent.change(nameInput, { target: { value: "   " } });
    expect(saveBtn).toBeDisabled();

    // Unchanged after trim keeps save disabled
    fireEvent.change(nameInput, { target: { value: "  Lan Nguyen  " } });
    expect(saveBtn).toBeDisabled();
    expect(updateStaff).not.toHaveBeenCalled();

    // Opening password reset closes rename drawer
    fireEvent.click(resetBtn);
    expect(resetBtn).toHaveAttribute("aria-expanded", "true");
    expect(renameBtn).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByLabelText("Họ và tên mới cho staff_lan")).not.toBeInTheDocument();

    // Re-open rename and submit trimmed full_name
    fireEvent.click(renameBtn);
    const reopenedInput = screen.getByLabelText("Họ và tên mới cho staff_lan");
    fireEvent.change(reopenedInput, { target: { value: "  Nguyễn Thị Lan  " } });
    const reopenedSaveBtn = screen.getByRole("button", { name: "Lưu tên" });
    expect(reopenedSaveBtn).toBeEnabled();

    fireEvent.click(reopenedSaveBtn);

    await waitFor(() =>
      expect(updateStaff).toHaveBeenCalledWith("ws-1", "u-1", {
        full_name: "Nguyễn Thị Lan",
      })
    );
    expect(await screen.findByText("Nguyễn Thị Lan")).toBeInTheDocument();
    expect(
      screen.getByText(/Đã cập nhật tên hiển thị cho "staff_lan" thành "Nguyễn Thị Lan"\./)
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Họ và tên mới cho staff_lan")).not.toBeInTheDocument();
  });

  it("shows an error notice when staff rename fails and closes rename drawer when remove is clicked", async () => {
    vi.spyOn(portalConfigService, "listStaff").mockResolvedValue({
      workspace_id: "ws-1",
      staff: [sampleMember],
    });
    vi.spyOn(portalConfigService, "updateStaff").mockRejectedValueOnce(
      new Error("Không thể cập nhật tên")
    );

    render(<StaffManagementPanel workspaceId="ws-1" />);

    const renameBtn = await screen.findByRole("button", { name: /Đổi tên/i });
    fireEvent.click(renameBtn);
    fireEvent.change(screen.getByLabelText("Họ và tên mới cho staff_lan"), {
      target: { value: "Trần Minh" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Lưu tên" }));

    expect(await screen.findByText("Không thể cập nhật tên")).toBeInTheDocument();
    // Clicking remove closes the inline rename drawer before opening ConfirmDialog
    fireEvent.click(screen.getByRole("button", { name: /Gỡ/i }));
    expect(screen.queryByLabelText("Họ và tên mới cho staff_lan")).not.toBeInTheDocument();
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });
});
