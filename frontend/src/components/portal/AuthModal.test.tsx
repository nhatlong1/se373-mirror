import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { authService } from "@/services/authService";
import { AuthModal } from "./AuthModal";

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
    fireEvent.change(screen.getByLabelText(/Tên Doanh nghiệp \/ Cửa hàng ban đầu/i), {
      target: { value: "Tiệm Hoa Mộc Miên" },
    });
    expect(screen.queryByText(/\(Slug\)/i)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Mã định danh doanh nghiệp")).toBeInTheDocument();
  });

  it("renders Vietnamese role labels without RBAC jargon when signed in", () => {
    render(
      <AuthModal
        isOpen={true}
        onClose={vi.fn()}
        currentUser={{
          user_id: "u-1",
          username: "owner_mocmien",
          email: "owner@mocmien.vn",
          role: "owner",
          full_name: "Nguyễn Minh Anh",
          created_at: "2026-01-01T00:00:00Z",
        }}
        workspaces={[
          {
            workspace_id: "moc-mien-florist",
            name: "Tiệm Hoa Mộc Miên",
            owner_id: "u-1",
            created_at: "2026-01-01T00:00:00Z",
          },
        ]}
        activeWorkspaceId="moc-mien-florist"
        onAuthSuccess={vi.fn()}
        onWorkspaceChange={vi.fn()}
        onLogout={vi.fn()}
      />
    );

    expect(screen.getAllByText("Chủ doanh nghiệp").length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/RBAC/i)).not.toBeInTheDocument();
  });

  it("opens directly on create_ws tab when initialTab='create_ws' and syncs when reopened", () => {
    const ownerUser = {
      user_id: "u-owner",
      username: "owner_demo",
      email: "owner@example.com",
      full_name: "Owner Demo",
      role: "owner" as const,
      created_at: "2026-01-01T00:00:00Z",
    };

    const { rerender } = render(
      <AuthModal
        isOpen={false}
        initialTab="login"
        onClose={vi.fn()}
        currentUser={ownerUser}
        workspaces={[]}
        activeWorkspaceId=""
        onAuthSuccess={vi.fn()}
        onWorkspaceChange={vi.fn()}
        onLogout={vi.fn()}
      />
    );

    rerender(
      <AuthModal
        isOpen={true}
        initialTab="create_ws"
        onClose={vi.fn()}
        currentUser={ownerUser}
        workspaces={[]}
        activeWorkspaceId=""
        onAuthSuccess={vi.fn()}
        onWorkspaceChange={vi.fn()}
        onLogout={vi.fn()}
      />
    );

    expect(screen.getByRole("tab", { name: "+ Tạo Workspace" })).toHaveAttribute(
      "aria-selected",
      "true"
    );
    expect(screen.getByLabelText(/Tên Doanh nghiệp \/ Cửa hàng \*/i)).toBeInTheDocument();
  });

  it("removes RBAC role select on registration, keeps workspace name and slug visible, and submits 'owner'", async () => {
    const registerSpy = vi.spyOn(authService, "register").mockResolvedValue({
      token: "tok-1",
      user: {
        user_id: "u-new",
        username: "new_owner",
        email: "new@biz.vn",
        full_name: "New Owner",
        role: "owner",
        created_at: "2026-01-01T00:00:00Z",
      },
      workspaces: [],
    });

    render(
      <AuthModal
        isOpen={true}
        initialTab="register"
        onClose={vi.fn()}
        currentUser={null}
        workspaces={[]}
        activeWorkspaceId=""
        onAuthSuccess={vi.fn()}
        onWorkspaceChange={vi.fn()}
        onLogout={vi.fn()}
      />
    );

    expect(screen.queryByLabelText(/Vai trò/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /Staff/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /Customer/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Khách hàng \(Customer\)/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Nhân viên CSKH \(Staff\)/i)).not.toBeInTheDocument();

    // Workspace name and identifier are both visible immediately
    expect(screen.getByLabelText(/Tên Doanh nghiệp \/ Cửa hàng ban đầu/i)).toBeInTheDocument();
    expect(screen.getByLabelText("Mã định danh doanh nghiệp")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Tên đăng nhập"), {
      target: { value: "new_owner" },
    });
    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "new@biz.vn" },
    });
    fireEvent.change(screen.getByLabelText("Mật khẩu"), {
      target: { value: "secret123" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Hoàn tất đăng ký" }));

    await waitFor(() => {
      expect(registerSpy).toHaveBeenCalledWith(
        "new_owner",
        "new@biz.vn",
        "secret123",
        "owner",
        "",
        undefined,
        undefined
      );
    });

    registerSpy.mockRestore();
  });
});
