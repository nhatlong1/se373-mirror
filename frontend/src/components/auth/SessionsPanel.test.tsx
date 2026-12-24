import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SESSION_UI_TEXT } from "@/config/constants";
import { authService } from "@/services/authService";
import { SessionsPanel } from "./SessionsPanel";

vi.mock("@/services/authService", () => ({
  authService: {
    listSessions: vi.fn(),
    revokeOtherSessions: vi.fn(),
  },
}));

describe("SessionsPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the error-state Retry button with at least 24x24px target classes and retries on click (SC 2.5.8)", async () => {
    const listSessionsMock = vi.mocked(authService.listSessions);
    listSessionsMock
      .mockRejectedValueOnce(new Error("Không thể tải phiên"))
      .mockResolvedValueOnce([]);

    render(<SessionsPanel />);

    const retryBtn = await screen.findByRole("button", { name: SESSION_UI_TEXT.RETRY });
    expect(retryBtn.className).toContain("min-h-6");
    expect(retryBtn.className).toContain("min-w-6");
    expect(retryBtn.className).toContain("py-1");

    fireEvent.click(retryBtn);

    await waitFor(() => {
      expect(listSessionsMock).toHaveBeenCalledTimes(2);
    });
    expect(await screen.findByText(SESSION_UI_TEXT.EMPTY)).toBeInTheDocument();
  });

  it("shows readable Vietnamese session labels and folds raw session_id UUID into Chi tiết kỹ thuật", async () => {
    const rawSessionId = "123e4567-e89b-12d3-a456-426614174000";
    vi.mocked(authService.listSessions).mockResolvedValue([
      {
        session_id: rawSessionId,
        created_at: "2026-01-10T08:00:00Z",
        expires_at: "2026-01-17T08:00:00Z",
        is_current: true,
      },
      {
        session_id: "999e4567-e89b-12d3-a456-426614174999",
        created_at: "2026-01-09T08:00:00Z",
        expires_at: "2026-01-16T08:00:00Z",
        is_current: false,
      },
    ]);

    render(<SessionsPanel />);

    expect(await screen.findByText("Phiên đang dùng trên thiết bị này")).toBeInTheDocument();
    expect(screen.getByText("Phiên đăng nhập #2")).toBeInTheDocument();
    expect(screen.queryByText(rawSessionId)).not.toBeInTheDocument();

    const disclosures = screen.getAllByRole("button", { name: /Chi tiết kỹ thuật/i });
    fireEvent.click(disclosures[0]);
    expect(screen.getByText(rawSessionId)).toBeInTheDocument();
  });
});
