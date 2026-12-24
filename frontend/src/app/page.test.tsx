import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { UI_TEXT } from "@/config/constants";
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
    vi.restoreAllMocks();
  });

  it("blocks unauthenticated ChatWidget rendering in production mode", async () => {
    vi.stubEnv("NODE_ENV", "production");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    const ui = await WidgetRootPage({
      searchParams: Promise.resolve({ workspace_id: "test-tenant" }),
    });
    render(ui);

    expect(screen.queryByTestId("chat-widget")).toBeNull();
    const launcher = screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT });
    expect(launcher).toBeInTheDocument();
    expect(warnSpy).toHaveBeenCalledTimes(1);

    fireEvent.click(launcher);
    expect(screen.getByText(UI_TEXT.BLOCKED_TITLE)).toBeInTheDocument();
    expect(screen.queryByText(/403/)).toBeNull();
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
