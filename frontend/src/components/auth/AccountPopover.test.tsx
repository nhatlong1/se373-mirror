import React from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SESSION_UI_TEXT } from "@/config/constants";
import { authService } from "@/services/authService";
import { AccountPopover } from "./AccountPopover";
import { User } from "@/types/auth";

vi.mock("@/services/authService", () => ({
  authService: {
    listSessions: vi.fn().mockResolvedValue([]),
    revokeOtherSessions: vi.fn().mockResolvedValue({ revoked_count: 0 }),
    clearSession: vi.fn(),
  },
}));

const MOCK_USER: User = {
  user_id: "u-1",
  username: "owner_mocmien",
  email: "owner@mocmien.vn",
  role: "owner",
  full_name: "Nguyễn Minh Anh",
  created_at: "2026-01-01T00:00:00Z",
};

describe("AccountPopover", () => {
  it("includes the visible username in the trigger accessible name (WCAG 2.5.3 Label in Name)", () => {
    render(<AccountPopover user={MOCK_USER} onLogout={vi.fn()} />);

    const trigger = screen.getByRole("button", { name: /Nguyễn Minh Anh/i });
    expect(trigger).not.toHaveAttribute("aria-label");
    expect(trigger).toHaveAttribute("aria-haspopup", "dialog");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
  });

  it("moves focus inside the popover on open, closes on Escape restoring focus, and closes when focus leaves", () => {
    render(
      <div>
        <AccountPopover user={MOCK_USER} onLogout={vi.fn()} />
        <button type="button">Next page control</button>
      </div>
    );

    const trigger = screen.getByRole("button", { name: /Nguyễn Minh Anh/i });
    const outsideBtn = screen.getByRole("button", { name: "Next page control" });

    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Menu tài khoản" });
    expect(dialog.contains(document.activeElement)).toBe(true);

    // Escape closes and returns focus to trigger
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Menu tài khoản" })).not.toBeInTheDocument();
    expect(document.activeElement).toBe(trigger);

    // Re-open and move focus outside (simulating Tabbing past the last control)
    fireEvent.click(trigger);
    expect(screen.getByRole("dialog", { name: "Menu tài khoản" })).toBeInTheDocument();

    act(() => {
      outsideBtn.focus();
    });
    expect(screen.queryByRole("dialog", { name: "Menu tài khoản" })).not.toBeInTheDocument();
    expect(document.activeElement).toBe(outsideBtn);
  });

  it("renders Vietnamese role badge instead of raw role code", () => {
    render(<AccountPopover user={MOCK_USER} onLogout={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: /Nguyễn Minh Anh/i }));
    expect(screen.getAllByText("Chủ doanh nghiệp").length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/^owner$/i)).not.toBeInTheDocument();
  });

  it("wires SessionsPanel revoke-all to onLogout after clearing local session", async () => {
    vi.mocked(authService.listSessions).mockResolvedValueOnce([
      {
        session_id: "sess-1",
        created_at: "2026-01-10T08:00:00Z",
        expires_at: "2026-01-17T08:00:00Z",
        is_current: true,
      },
    ]);
    vi.mocked(authService.revokeOtherSessions).mockResolvedValueOnce({ revoked_count: 1 });
    const onLogout = vi.fn();

    render(<AccountPopover user={MOCK_USER} onLogout={onLogout} />);

    fireEvent.click(screen.getByRole("button", { name: /Nguyễn Minh Anh/i }));
    fireEvent.click(await screen.findByRole("button", { name: SESSION_UI_TEXT.REVOKE_ALL }));
    fireEvent.click(screen.getByRole("button", { name: SESSION_UI_TEXT.CONFIRM }));

    await waitFor(() => {
      expect(authService.revokeOtherSessions).toHaveBeenCalledWith(false);
      expect(authService.clearSession).toHaveBeenCalled();
      expect(onLogout).toHaveBeenCalledTimes(1);
    });
  });
});
