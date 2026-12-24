import React from "react";
import { render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { UI_TEXT } from "@/config/constants";
import { DEFAULT_WIDGET_THEME, WorkspaceProfile } from "@/config/workspaces";
import { WidgetWindow } from "./WidgetWindow";

beforeAll(() => {
  if (!Element.prototype.scrollTo) {
    Element.prototype.scrollTo = vi.fn();
  }
});

const TEST_WORKSPACE: WorkspaceProfile = {
  id: "moc-mien-florist",
  displayName: "Mộc Miên Florist",
  assistantName: "Trợ lý Mộc Miên",
  greeting: "Xin chào anh/chị!",
  theme: DEFAULT_WIDGET_THEME,
  widgetTheme: "light",
  quickMenu: [],
};

function makeChatState(overrides: Record<string, unknown> = {}) {
  return {
    workspace: TEST_WORKSPACE,
    workspaceId: TEST_WORKSPACE.id,
    sessionId: "sess-1",
    messages: [],
    isOpen: true,
    isReady: true,
    isLoading: false,
    typingStatus: null,
    sendMessage: vi.fn(),
    interruptAnswer: vi.fn(),
    selectQuickMenuItem: vi.fn(),
    requestHumanEscalation: vi.fn(),
    startNewChat: vi.fn(),
    supportModalOpen: false,
    setSupportModalOpen: vi.fn(),
    handleSupportTicketCreated: vi.fn(),
    queuedMessages: [],
    removeQueuedMessage: vi.fn(),
    pendingReviews: [],
    unreadCount: 0,
    ...overrides,
  } as unknown as ReturnType<typeof import("@/hooks/useChat").useChat>;
}

describe("WidgetWindow pending review banner", () => {
  it("renders the pending status banner below AiNoticeBanner when pendingReviews is non-empty", () => {
    render(
      <WidgetWindow
        chatState={makeChatState({ pendingReviews: ["rev-internal-999"] })}
        isFullscreen={false}
        onMinimize={vi.fn()}
      />
    );

    const aiNotice = screen.getByText(UI_TEXT.AI_NOTICE);
    const pendingBanner = screen.getByRole("status");

    expect(pendingBanner).toHaveTextContent(UI_TEXT.PENDING_REVIEW_BANNER);
    // Internal review IDs must never be exposed in customer-facing UI
    expect(pendingBanner).not.toHaveTextContent("rev-internal-999");
    // Pending banner appears after AiNoticeBanner in DOM order
    expect(
      aiNotice.compareDocumentPosition(pendingBanner) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });

  it("hides the pending status banner when pendingReviews is empty", () => {
    render(
      <WidgetWindow
        chatState={makeChatState({ pendingReviews: [] })}
        isFullscreen={false}
        onMinimize={vi.fn()}
      />
    );

    expect(screen.queryByText(UI_TEXT.PENDING_REVIEW_BANNER)).not.toBeInTheDocument();
  });
});
