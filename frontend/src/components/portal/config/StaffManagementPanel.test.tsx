import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { portalConfigService } from "@/services/portalConfigService";
import { StaffManagementPanel } from "./StaffManagementPanel";

describe("StaffManagementPanel", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("exposes aria-expanded on password reset and remove confirmation buttons", async () => {
    vi.spyOn(portalConfigService, "listStaff").mockResolvedValue({
      workspace_id: "ws-1",
      staff: [
        {
          user_id: "u-1",
          workspace_id: "ws-1",
          username: "staff_lan",
          email: "lan@example.com",
          full_name: "Lan Nguyen",
          role: "staff",
          is_active: true,
          created_at: "2026-01-01T00:00:00Z",
        },
      ],
    });

    render(<StaffManagementPanel workspaceId="ws-1" />);

    const resetBtn = await screen.findByRole("button", { name: /Đổi mật khẩu/i });
    const removeBtn = screen.getByRole("button", { name: /Gỡ/i });

    expect(resetBtn).toHaveAttribute("aria-expanded", "false");
    expect(removeBtn).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(resetBtn);
    expect(resetBtn).toHaveAttribute("aria-expanded", "true");
    expect(removeBtn).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByLabelText("Mật khẩu tạm mới cho staff_lan")).toBeInTheDocument();

    fireEvent.click(removeBtn);
    expect(resetBtn).toHaveAttribute("aria-expanded", "false");
    expect(removeBtn).toHaveAttribute("aria-expanded", "true");

    fireEvent.click(removeBtn);
    expect(removeBtn).toHaveAttribute("aria-expanded", "false");
  });
});
