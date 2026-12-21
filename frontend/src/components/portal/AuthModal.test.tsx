import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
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
});
