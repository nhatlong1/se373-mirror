import React, { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { UI_TEXT } from "@/config/constants";
import { DEFAULT_WIDGET_THEME, WorkspaceProfile } from "@/config/workspaces";
import { ChatWidget } from "./ChatWidget";

beforeAll(() => {
  if (!Element.prototype.scrollTo) {
    Element.prototype.scrollTo = vi.fn();
  }
});

const TEST_WORKSPACE: WorkspaceProfile = {
  id: "ws-test",
  displayName: "Mộc Miên Test",
  assistantName: "Trợ lý Mộc Miên",
  greeting: "Xin chào quý khách!",
  theme: DEFAULT_WIDGET_THEME,
  widgetTheme: "light",
  quickMenu: [],
};

const mockUseChat = vi.fn();

vi.mock("@/hooks/useChat", () => ({
  useChat: (...args: unknown[]) => mockUseChat(...args),
}));

function setupMockChat({
  initialOpen = false,
  isReady = true,
  unreadCount = 0,
  pendingReviews = [] as string[],
} = {}) {
  mockUseChat.mockImplementation(() => {
    const [isOpen, setIsOpen] = useState(initialOpen);
    const [supportModalOpen, setSupportModalOpen] = useState(false);

    return {
      workspace: TEST_WORKSPACE,
      workspaceId: TEST_WORKSPACE.id,
      sessionId: "sess-test",
      messages: [],
      isOpen,
      isReady,
      isLoading: false,
      typingStatus: null,
      openChat: () => setIsOpen(true),
      closeChat: () => setIsOpen(false),
      sendMessage: vi.fn(),
      retryMessage: vi.fn(),
      interruptAnswer: vi.fn(),
      selectQuickMenuItem: vi.fn(),
      requestHumanEscalation: vi.fn(),
      startNewChat: vi.fn(),
      supportModalOpen,
      setSupportModalOpen,
      handleSupportTicketCreated: vi.fn(),
      queuedMessages: [],
      removeQueuedMessage: vi.fn(),
      pendingReviews,
      unreadCount,
    };
  });
}

describe("ChatWidget focus coordination", () => {
  it("does not steal focus on initial page load", () => {
    setupMockChat({ initialOpen: false, isReady: true });
    render(
      <div>
        <button type="button">Host page button</button>
        <ChatWidget />
      </div>
    );

    const hostBtn = screen.getByRole("button", { name: "Host page button" });
    hostBtn.focus();
    expect(document.activeElement).toBe(hostBtn);
  });

  it("moves focus into the chat input on open and returns focus to launcher on minimize", () => {
    setupMockChat({ initialOpen: false, isReady: true });
    render(<ChatWidget />);

    const launcher = screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT });
    launcher.focus();
    fireEvent.click(launcher);

    const textarea = screen.getByRole("textbox", { name: UI_TEXT.INPUT_LABEL });
    expect(document.activeElement).toBe(textarea);

    const minimizeBtn = screen.getByRole("button", { name: UI_TEXT.MINIMIZE });
    fireEvent.click(minimizeBtn);

    expect(document.activeElement).toBe(launcher);
    expect(document.activeElement).not.toBe(document.body);
  });

  it("falls back to the minimize button when opening before chat input is ready", () => {
    setupMockChat({ initialOpen: false, isReady: false });
    render(<ChatWidget />);

    const launcher = screen.getByRole("button", { name: UI_TEXT.OPEN_CHAT });
    launcher.focus();
    fireEvent.click(launcher);

    const minimizeBtn = screen.getByRole("button", { name: UI_TEXT.MINIMIZE });
    expect(document.activeElement).toBe(minimizeBtn);
  });

  it("passes unreadCount and pendingReviews to WidgetLauncher and WidgetWindow", () => {
    setupMockChat({
      initialOpen: false,
      isReady: true,
      unreadCount: 2,
      pendingReviews: ["rev-1"],
    });
    render(<ChatWidget />);

    const expectedLabel = `${UI_TEXT.OPEN_CHAT} (2 ${UI_TEXT.UNREAD_MESSAGES_SUFFIX})`;
    expect(screen.getByRole("button", { name: expectedLabel })).toBeInTheDocument();
    expect(screen.getByTestId("launcher-unread-badge")).toHaveTextContent("2");
  });
});
