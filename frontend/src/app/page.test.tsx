import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import HomePage from "./page";
import { authService } from "@/services/authService";

const mockReplace = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: mockReplace,
    push: vi.fn(),
  }),
}));

vi.mock("@/services/authService", () => ({
  authService: {
    getCurrentUser: vi.fn(),
  },
}));

describe("HomePage (/)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows the branded BizCare entry hub with links to /portal and /staff/inbox when signed out", async () => {
    vi.mocked(authService.getCurrentUser).mockReturnValue(null);

    const { container } = render(<HomePage />);

    const portalLink = await screen.findByRole("link", { name: /Cổng doanh nghiệp/i });
    const staffLink = screen.getByRole("link", { name: /Hộp thư hỗ trợ/i });

    expect(portalLink).toHaveAttribute("href", "/portal");
    expect(staffLink).toHaveAttribute("href", "/staff/inbox");
    expect(mockReplace).not.toHaveBeenCalled();
    expect(container.innerHTML).not.toContain("bizcare-widget");
  });

  it("redirects signed-in owners to /portal", async () => {
    vi.mocked(authService.getCurrentUser).mockReturnValue({
      user_id: "u-owner",
      username: "owner_demo",
      email: "owner@example.com",
      full_name: "Owner Demo",
      role: "owner",
      created_at: "2026-01-01T00:00:00Z",
    });

    render(<HomePage />);

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith("/portal");
    });
  });

  it("redirects signed-in staff to /staff/inbox", async () => {
    vi.mocked(authService.getCurrentUser).mockReturnValue({
      user_id: "u-staff",
      username: "staff_demo",
      email: "staff@example.com",
      full_name: "Staff Demo",
      role: "staff",
      created_at: "2026-01-01T00:00:00Z",
    });

    render(<HomePage />);

    await waitFor(() => {
      expect(mockReplace).toHaveBeenCalledWith("/staff/inbox");
    });
  });
});
