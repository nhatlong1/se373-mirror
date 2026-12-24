import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { UI_TEXT } from "@/config/constants";
import { WidgetLauncher } from "./WidgetLauncher";

describe("WidgetLauncher status badges", () => {
  it("renders the default green online dot when unreadCount is 0 and no reviews are pending", () => {
    render(<WidgetLauncher onClick={vi.fn()} unreadCount={0} hasPendingReviews={false} />);

    const button = screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT });
    expect(button).toHaveAttribute("title", UI_TEXT.OPEN_CHAT);
    expect(screen.getByTestId("launcher-online-indicator")).toBeInTheDocument();
    expect(screen.queryByTestId("launcher-pending-indicator")).not.toBeInTheDocument();
    expect(screen.queryByTestId("launcher-unread-badge")).not.toBeInTheDocument();
  });

  it("renders an amber waiting indicator when reviews are pending and unreadCount is 0", () => {
    render(<WidgetLauncher onClick={vi.fn()} unreadCount={0} hasPendingReviews={true} />);

    const expectedLabel = `${UI_TEXT.OPEN_CHAT} (${UI_TEXT.PENDING_REVIEW_LAUNCHER_STATUS})`;
    const button = screen.getByRole("button", { name: expectedLabel });
    expect(button).toHaveAttribute("title", expectedLabel);
    expect(screen.getByTestId("launcher-pending-indicator")).toBeInTheDocument();
    expect(screen.queryByTestId("launcher-unread-badge")).not.toBeInTheDocument();
    expect(screen.queryByTestId("launcher-online-indicator")).not.toBeInTheDocument();
  });

  it("renders a numeric unread badge and updates accessible label when unreadCount > 0", () => {
    render(<WidgetLauncher onClick={vi.fn()} unreadCount={3} hasPendingReviews={true} />);

    const expectedLabel = `${UI_TEXT.OPEN_CHAT} (3 ${UI_TEXT.UNREAD_MESSAGES_SUFFIX})`;
    const button = screen.getByRole("button", { name: expectedLabel });
    expect(button).toHaveAttribute("title", expectedLabel);

    const badge = screen.getByTestId("launcher-unread-badge");
    expect(badge).toHaveTextContent("3");
    expect(screen.queryByTestId("launcher-pending-indicator")).not.toBeInTheDocument();
  });

  it("caps displayed unread badge text at 99+ while keeping exact count in accessible label", () => {
    render(<WidgetLauncher onClick={vi.fn()} unreadCount={120} hasPendingReviews={false} />);

    const expectedLabel = `${UI_TEXT.OPEN_CHAT} (120 ${UI_TEXT.UNREAD_MESSAGES_SUFFIX})`;
    expect(screen.getByRole("button", { name: expectedLabel })).toBeInTheDocument();
    expect(screen.getByTestId("launcher-unread-badge")).toHaveTextContent("99+");
  });
});
