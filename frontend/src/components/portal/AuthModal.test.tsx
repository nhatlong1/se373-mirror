import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthModal } from "./AuthModal";
import { authService } from "@/services/authService";

describe("AuthModal demo accounts quick-select (#92 / #93)", () => {
  const originalFlag = process.env.NEXT_PUBLIC_ENABLE_DEMO_ACCOUNTS;

  afterEach(() => {
    if (originalFlag === undefined) {
      delete process.env.NEXT_PUBLIC_ENABLE_DEMO_ACCOUNTS;
    } else {
      process.env.NEXT_PUBLIC_ENABLE_DEMO_ACCOUNTS = originalFlag;
    }
  });

  it("displays demo accounts when enabled and auto-fills login inputs on click", () => {
    process.env.NEXT_PUBLIC_ENABLE_DEMO_ACCOUNTS = "true";

    render(
      <AuthModal
        isOpen={true}
        onClose={vi.fn()}
        currentUser={null}
        workspaces={[]}
        activeWorkspaceId=""
        onAuthSuccess={vi.fn()}
        onWorkspaceChange={vi.fn()}
        onLogout={vi.fn()}
      />
    );

    expect(screen.getByText(/Chọn nhanh tài khoản mẫu/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Chủ phòng tập Iron Việt/i }));

    expect(screen.getByLabelText(/Tên đăng nhập hoặc Email/i)).toHaveValue("owner_ironviet");
    expect(screen.getByLabelText(/Mật khẩu/i)).toHaveValue("password123");
  });

  it("hides demo accounts completely when NEXT_PUBLIC_ENABLE_DEMO_ACCOUNTS is false", () => {
    process.env.NEXT_PUBLIC_ENABLE_DEMO_ACCOUNTS = "false";

    render(
      <AuthModal
        isOpen={true}
        onClose={vi.fn()}
        currentUser={null}
        workspaces={[]}
        activeWorkspaceId=""
        onAuthSuccess={vi.fn()}
        onWorkspaceChange={vi.fn()}
        onLogout={vi.fn()}
      />
    );

    expect(screen.queryByText(/Chọn nhanh tài khoản mẫu/i)).not.toBeInTheDocument();
    expect(screen.queryByText("owner_mocmien")).not.toBeInTheDocument();
  });

  it("wires SlidingTabs role=tab buttons to matching role=tabpanel containers", () => {
    render(
      <AuthModal
        isOpen={true}
        onClose={vi.fn()}
        currentUser={null}
        workspaces={[]}
        activeWorkspaceId=""
        onAuthSuccess={vi.fn()}
        onWorkspaceChange={vi.fn()}
        onLogout={vi.fn()}
      />
    );

    const loginTab = screen.getByRole("tab", { name: "Đăng nhập" });
    const registerTab = screen.getByRole("tab", { name: "Đăng ký Doanh nghiệp" });

    const loginPanel = screen.getByRole("tabpanel", { name: "Đăng nhập" });
    expect(loginPanel).toHaveAttribute("id", loginTab.getAttribute("aria-controls"));
    expect(loginPanel).toHaveAttribute("aria-labelledby", loginTab.getAttribute("id"));
    expect(loginPanel).toHaveAttribute("tabindex", "0");

    fireEvent.click(registerTab);
    const registerPanel = screen.getByRole("tabpanel", { name: "Đăng ký Doanh nghiệp" });
    expect(registerPanel).toHaveAttribute("id", registerTab.getAttribute("aria-controls"));
    expect(registerPanel).toHaveAttribute("aria-labelledby", registerTab.getAttribute("id"));
  });

  it("restricts Portal self-registration to owner accounts without customer or staff role options", async () => {
    const registerSpy = vi.spyOn(authService, "register").mockResolvedValue({
      token: "new-token",
      user: {
        user_id: "u-new",
        username: "new_owner",
        email: "new@owner.vn",
        full_name: "Chủ mới",
        role: "owner",
        created_at: "2026-01-01T00:00:00Z",
      },
      workspaces: [],
    });

    const onAuthSuccess = vi.fn();
    render(
      <AuthModal
        isOpen={true}
        onClose={vi.fn()}
        currentUser={null}
        workspaces={[]}
        activeWorkspaceId=""
        onAuthSuccess={onAuthSuccess}
        onWorkspaceChange={vi.fn()}
        onLogout={vi.fn()}
      />
    );

    fireEvent.click(screen.getByRole("tab", { name: "Đăng ký Doanh nghiệp" }));

    expect(screen.queryByLabelText(/Vai trò/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Khách hàng \(Customer\)/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Nhân viên CSKH \(Staff\)/i)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Tên đăng nhập"), { target: { value: "new_owner" } });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "new@owner.vn" } });
    fireEvent.change(screen.getByLabelText("Mật khẩu"), { target: { value: "password123" } });
    fireEvent.click(screen.getByRole("button", { name: "Hoàn tất đăng ký" }));

    await waitFor(() => {
      expect(registerSpy).toHaveBeenCalledWith(
        "new_owner",
        "new@owner.vn",
        "password123",
        "owner",
        "",
        undefined,
        undefined
      );
    });

    registerSpy.mockRestore();
  });
});
