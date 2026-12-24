import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CHAT_CONSTANTS } from "@/config/constants";
import { chatService } from "@/services/chatService";
import { loadChatSession } from "@/services/chatStorage";
import { useChat } from "./useChat";

const WORKSPACE_ID = "moc-mien-florist";
const STORAGE_KEY = `bizcare:chat:${WORKSPACE_ID}`;

function createWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

describe("useChat pending review persistence, mount polling, and unread tracking", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.spyOn(chatService, "registerWidgetBootstrap").mockImplementation(() => {});
    vi.spyOn(chatService, "getWidgetSession").mockReturnValue({
      workspaceId: WORKSPACE_ID,
      sessionId: "sess-restored",
      token: "tok-123",
    });
    vi.spyOn(chatService, "onWidgetSessionChange").mockReturnValue(() => {});
    vi.spyOn(chatService, "bootstrapWidgetSession").mockResolvedValue(null);
    vi.spyOn(chatService, "fetchNotifications").mockResolvedValue([]);
    vi.spyOn(chatService, "fetchUpdates").mockResolvedValue([]);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("rehydrates pendingReviews and unreadCount from localStorage and runs a one-shot mount check", async () => {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        sessionId: "sess-restored",
        messages: [
          {
            id: "m1",
            sender: "agent",
            text: "Đang chờ nhân viên duyệt",
            timestamp: "2026-12-23T10:00:00.000Z",
          },
        ],
        isOpen: false,
        savedAt: Date.now(),
        pendingReviews: ["rev-1"],
        unreadCount: 1,
      })
    );

    const fetchUpdatesSpy = vi.spyOn(chatService, "fetchUpdates").mockResolvedValueOnce([
      {
        review_id: "rev-1",
        status: "approved",
        reply: "Đơn của anh/chị đã được đổi sang size L ạ.",
        timestamp: "2026-12-23T10:05:00.000Z",
      },
    ]);

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });

    await waitFor(() => {
      expect(fetchUpdatesSpy).toHaveBeenCalledWith(WORKSPACE_ID, "sess-restored");
      expect(result.current.messages).toHaveLength(2);
    });

    expect(result.current.messages[1].text).toBe("Đơn của anh/chị đã được đổi sang size L ạ.");
    expect(result.current.pendingReviews).toEqual([]);
    // 1 restored unread + 1 new approved reply while minimized
    expect(result.current.unreadCount).toBe(2);

    // Opening chat resets unreadCount to 0 and persists it
    act(() => {
      result.current.openChat();
    });
    expect(result.current.isOpen).toBe(true);
    expect(result.current.unreadCount).toBe(0);

    await waitFor(() => {
      const stored = loadChatSession(WORKSPACE_ID);
      expect(stored?.unreadCount).toBe(0);
      expect(stored?.pendingReviews).toEqual([]);
    });
  });

  it("fetches already-decided staff replies on mount for pre-release sessions lacking pendingReviews", async () => {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        sessionId: "sess-restored",
        messages: [
          {
            id: "m-legacy",
            sender: "user",
            text: "Cho mình hỏi đơn hàng",
            timestamp: "2026-12-23T09:00:00.000Z",
          },
        ],
        isOpen: true,
        savedAt: Date.now(),
      })
    );

    const fetchUpdatesSpy = vi.spyOn(chatService, "fetchUpdates").mockResolvedValueOnce([
      {
        review_id: "rev-legacy",
        status: "approved",
        reply: "Nhân viên đã xác nhận đơn hàng cho anh/chị.",
        timestamp: "2026-12-23T09:02:00.000Z",
      },
    ]);

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });

    await waitFor(() => {
      expect(fetchUpdatesSpy).toHaveBeenCalledTimes(1);
      expect(result.current.messages).toHaveLength(2);
    });

    expect(result.current.messages[1].text).toBe("Nhân viên đã xác nhận đơn hàng cho anh/chị.");
    // Widget is open, so unreadCount stays 0
    expect(result.current.unreadCount).toBe(0);
  });

  it("polls on interval while pendingReviews is non-empty and increments unreadCount when minimized", async () => {
    vi.useFakeTimers();

    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        sessionId: "sess-restored",
        messages: [
          {
            id: "m1",
            sender: "agent",
            text: "Đang chờ nhân viên duyệt",
            timestamp: "2026-12-23T10:00:00.000Z",
          },
        ],
        isOpen: false,
        savedAt: Date.now(),
        pendingReviews: ["rev-2"],
        unreadCount: 0,
      })
    );

    const fetchUpdatesSpy = vi
      .spyOn(chatService, "fetchUpdates")
      .mockResolvedValueOnce([]) // one-shot mount check: not decided yet
      .mockResolvedValueOnce([
        {
          review_id: "rev-2",
          status: "approved",
          reply: "Phản hồi sau khi nhân viên duyệt.",
          timestamp: "2026-12-23T10:06:00.000Z",
        },
      ]);

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });

    // Flush mount effects & one-shot check
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(fetchUpdatesSpy).toHaveBeenCalledTimes(1);
    expect(result.current.pendingReviews).toEqual(["rev-2"]);
    expect(result.current.unreadCount).toBe(0);

    // Advance one polling interval
    await act(async () => {
      await vi.advanceTimersByTimeAsync(CHAT_CONSTANTS.REVIEW_POLL_INTERVAL_MS);
    });

    expect(fetchUpdatesSpy).toHaveBeenCalledTimes(2);
    expect(result.current.pendingReviews).toEqual([]);
    expect(result.current.unreadCount).toBe(1);
    expect(result.current.messages[result.current.messages.length - 1].text).toBe(
      "Phản hồi sau khi nhân viên duyệt."
    );
  });

  it("increments unreadCount when ticket notifications arrive while minimized", async () => {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        sessionId: "sess-restored",
        messages: [
          {
            id: "m1",
            sender: "agent",
            text: "Xin chào",
            timestamp: "2026-12-23T10:00:00.000Z",
          },
        ],
        isOpen: false,
        savedAt: Date.now(),
        pendingReviews: [],
        unreadCount: 0,
      })
    );

    vi.spyOn(chatService, "fetchNotifications").mockResolvedValueOnce([
      {
        notification_id: "note-1",
        ticket_id: "TK-1",
        text: "Phiếu hỗ trợ của anh/chị đang được xử lý.",
        created_at: "2026-12-23T10:07:00.000Z",
      },
    ]);

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });

    await waitFor(() => {
      expect(result.current.messages).toHaveLength(2);
    });
    expect(result.current.unreadCount).toBe(1);
  });

  it("clears pendingReviews and unreadCount in both state and localStorage on startNewChat", async () => {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        sessionId: "sess-restored",
        messages: [
          {
            id: "m1",
            sender: "agent",
            text: "Đang chờ duyệt",
            timestamp: "2026-12-23T10:00:00.000Z",
          },
        ],
        isOpen: false,
        savedAt: Date.now(),
        pendingReviews: ["rev-stale-1", "rev-stale-2"],
        unreadCount: 4,
      })
    );

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });

    await waitFor(() => {
      expect(result.current.isReady).toBe(true);
      expect(result.current.pendingReviews).toEqual(["rev-stale-1", "rev-stale-2"]);
      expect(result.current.unreadCount).toBe(4);
    });

    act(() => {
      result.current.startNewChat();
    });

    expect(result.current.pendingReviews).toEqual([]);
    expect(result.current.unreadCount).toBe(0);
    expect(result.current.sessionId).not.toBe("sess-restored");

    const stored = loadChatSession(WORKSPACE_ID);
    expect(stored?.sessionId).toBe(result.current.sessionId);
    expect(stored?.pendingReviews).toEqual([]);
    expect(stored?.unreadCount).toBe(0);
  });
});
