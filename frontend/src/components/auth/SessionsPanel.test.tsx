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
});
