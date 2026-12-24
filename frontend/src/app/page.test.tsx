import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import WidgetRootPage from "./page";

vi.mock("@/components/widget/ChatWidget", () => ({
  ChatWidget: ({ workspaceId }: { workspaceId?: string }) => (
    <div className="bizcare-widget" data-testid="chat-widget">
      ChatWidget:{workspaceId}
    </div>
  ),
}));

describe("WidgetRootPage (/)", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("blocks unauthenticated ChatWidget rendering in production mode", async () => {
    vi.stubEnv("NODE_ENV", "production");

    const ui = await WidgetRootPage({
      searchParams: Promise.resolve({ workspace_id: "test-tenant" }),
    });
    const { container } = render(ui);

    expect(screen.queryByTestId("chat-widget")).toBeNull();
    expect(container.innerHTML).not.toContain("bizcare-widget");
    expect(screen.getByText("Nhúng Widget bị Từ chối")).toBeInTheDocument();
  });

  it("keeps developer preview behavior when explicitly running in development mode", async () => {
    vi.stubEnv("NODE_ENV", "development");

    const ui = await WidgetRootPage({
      searchParams: Promise.resolve({ workspace_id: "moc-mien-florist" }),
    });
    render(ui);

    expect(screen.getByTestId("chat-widget")).toHaveTextContent("ChatWidget:moc-mien-florist");
  });
});
