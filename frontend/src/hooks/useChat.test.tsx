import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CHAT_CONSTANTS } from "@/config/constants";
import { chatService } from "@/services/chatService";
import { loadChatSession, saveChatSession } from "@/services/chatStorage";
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

describe("useChat delivery status, retry, and confirmation recovery", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
    vi.spyOn(chatService, "fetchNotifications").mockResolvedValue([]);
    vi.spyOn(chatService, "bootstrapWidgetSession").mockResolvedValue(null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("marks failed user message as error, appends error notice, and retries cleanly on retryMessage", async () => {
    const sendSpy = vi
      .spyOn(chatService, "sendMessage")
      .mockRejectedValueOnce(new Error("Network down"))
      .mockResolvedValueOnce({
        reply: "Dạ, đơn hàng DH001 đang giao ạ.",
        timestamp: "2026-12-23T10:05:00Z",
      });

    const { result } = renderHook(
      () => useChat({ workspaceId: "moc-mien-florist" }),
      { wrapper: createWrapper() }
    );

    await waitFor(() => expect(result.current.isReady).toBe(true));

    act(() => {
      result.current.sendMessage("Kiểm tra đơn DH001");
    });

    await waitFor(() => {
      const failedUser = result.current.messages.find(
        (m) => m.sender === "user" && m.text === "Kiểm tra đơn DH001"
      );
      expect(failedUser?.status).toBe("error");
    });

    const failedUser = result.current.messages.find(
      (m) => m.sender === "user" && m.status === "error"
    )!;
    const errorNotice = result.current.messages.find(
      (m) => m.sender === "system" && m.variant === "error"
    );
    expect(errorNotice).toBeDefined();
    expect(errorNotice?.relatedMessageId).toBe(failedUser.id);

    // Retry removes the failed bubble + error notice and re-submits the original text
    act(() => {
      result.current.retryMessage(failedUser.id);
    });

    await waitFor(() => {
      expect(
        result.current.messages.some((m) => m.text === "Dạ, đơn hàng DH001 đang giao ạ.")
      ).toBe(true);
    });

    expect(sendSpy).toHaveBeenCalledTimes(2);
    expect(sendSpy.mock.calls[1][0].message).toBe("Kiểm tra đơn DH001");

    // Old failed user message and error notice were removed; retried message is marked sent
    expect(result.current.messages.some((m) => m.id === failedUser.id)).toBe(false);
    expect(result.current.messages.some((m) => m.sender === "system" && m.variant === "error")).toBe(
      false
    );
    const sentUser = result.current.messages.find(
      (m) => m.sender === "user" && m.text === "Kiểm tra đơn DH001"
    );
    expect(sentUser?.status).toBe("sent");
  });

  it("keeps awaiting_confirmation true when confirmation send fails, and clears it only on success", async () => {
    vi.spyOn(chatService, "sendMessage")
      .mockResolvedValueOnce({
        reply: "Anh/chị xác nhận hủy lịch BKS001 nhé?",
        timestamp: "2026-12-23T10:10:00Z",
        awaiting_confirmation: true,
        confirmation_actions: ["Đồng ý", "Không đồng ý"],
      })
      .mockRejectedValueOnce(new Error("Temporary outage"))
      .mockResolvedValueOnce({
        reply: "Em đã hủy lịch BKS001 giúp anh/chị rồi ạ.",
        timestamp: "2026-12-23T10:11:00Z",
      });

    const { result } = renderHook(
      () => useChat({ workspaceId: "moc-mien-florist" }),
      { wrapper: createWrapper() }
    );

    await waitFor(() => expect(result.current.isReady).toBe(true));

    // Step 1: Agent asks for confirmation
    act(() => {
      result.current.sendMessage("Hủy lịch BKS001");
    });

    await waitFor(() => {
      expect(
        result.current.messages.some((m) => m.awaiting_confirmation === true)
      ).toBe(true);
    });

    // Step 2: Customer clicks "Đồng ý", network fails -> awaiting_confirmation must remain true
    act(() => {
      result.current.sendMessage("Đồng ý");
    });

    await waitFor(() => {
      expect(
        result.current.messages.some((m) => m.sender === "system" && m.variant === "error")
      ).toBe(true);
    });

    const confirmAgentMsgAfterError = result.current.messages.find(
      (m) => m.sender === "agent" && m.text.includes("xác nhận hủy lịch")
    );
    expect(confirmAgentMsgAfterError?.awaiting_confirmation).toBe(true);

    // Step 3: Customer clicks "Đồng ý" again, request succeeds -> awaiting_confirmation clears
    act(() => {
      result.current.sendMessage("Đồng ý");
    });

    await waitFor(() => {
      expect(
        result.current.messages.some((m) => m.text.includes("Em đã hủy lịch BKS001"))
      ).toBe(true);
    });

    const confirmAgentMsgAfterSuccess = result.current.messages.find(
      (m) => m.sender === "agent" && m.text.includes("xác nhận hủy lịch")
    );
    expect(confirmAgentMsgAfterSuccess?.awaiting_confirmation).toBe(false);
  });

  it("clears sending status without error and appends info notice when user clicks Stop", async () => {
    vi.spyOn(chatService, "sendMessage").mockImplementation(
      (_payload, signal) =>
        new Promise((_resolve, reject) => {
          signal?.addEventListener("abort", () => {
            const err = new Error("Aborted");
            err.name = "AbortError";
            reject(err);
          });
        })
    );

    const { result } = renderHook(
      () => useChat({ workspaceId: "moc-mien-florist" }),
      { wrapper: createWrapper() }
    );

    await waitFor(() => expect(result.current.isReady).toBe(true));

    act(() => {
      result.current.sendMessage("Câu hỏi đang chờ");
    });

    await waitFor(() => {
      const sendingMsg = result.current.messages.find((m) => m.text === "Câu hỏi đang chờ");
      expect(sendingMsg?.status).toBe("sending");
    });

    act(() => {
      result.current.interruptAnswer();
    });

    await waitFor(() => {
      const stopNotice = result.current.messages.find(
        (m) => m.sender === "system" && m.text === "Đã dừng trả lời."
      );
      expect(stopNotice?.variant).toBe("info");
    });

    const userMsg = result.current.messages.find((m) => m.text === "Câu hỏi đang chờ");
    expect(userMsg?.status).toBeUndefined();
    expect(
      result.current.messages.some((m) => m.sender === "system" && m.variant === "error")
    ).toBe(false);
  });

  it("converts persisted sending messages to error status on localStorage hydrate", () => {
    saveChatSession("moc-mien-florist", {
      sessionId: "sess-reload",
      isOpen: true,
      messages: [
        {
          id: "u-stuck",
          sender: "user",
          text: "Tin nhắn bị reload giữa chừng",
          timestamp: "2026-12-23T10:00:00Z",
          status: "sending",
        },
      ],
    });

    const restored = loadChatSession("moc-mien-florist");
    expect(restored?.messages[0].status).toBe("error");
  });

  it("renders progressive multi-intent parts while still loading and reconciles cleanly on done without duplicating text", async () => {
    let emitStatus: ((status: { stage: string; message: string }) => void) | undefined;
    let emitPartial:
      | ((part: {
          index: number;
          handler: string;
          text: string;
          citations?: { index: number; doc_id: string; title: string }[];
        }) => void)
      | undefined;
    let resolveTurn: ((value: {
      reply: string;
      timestamp: string;
      citations?: { index: number; doc_id: string; title: string }[];
    }) => void) | undefined;

    vi.spyOn(chatService, "sendMessage").mockImplementation(
      (_payload, _signal, onStatus, onPartial) => {
        emitStatus = onStatus;
        emitPartial = onPartial;
        return new Promise((resolve) => {
          resolveTurn = resolve;
        });
      }
    );

    const { result } = renderHook(
      () => useChat({ workspaceId: "moc-mien-florist" }),
      { wrapper: createWrapper() }
    );
    await waitFor(() => expect(result.current.isReady).toBe(true));
    const initialCount = result.current.messages.length;

    act(() => {
      result.current.sendMessage("Có tulip vàng không và đơn MM10002 khi nào giao?");
    });

    await waitFor(() => expect(emitPartial).toBeDefined());

    // First intent completes and streams eagerly while second intent is still running
    act(() => {
      emitPartial?.({
        index: 0,
        handler: "uc02",
        text: "Dạ tiệm có hoa tulip vàng giá từ 350.000đ ạ.",
        citations: [{ index: 1, doc_id: "san-pham.md", title: "Danh mục hoa" }],
      });
      emitStatus?.({ stage: "uc03", message: "Đang kiểm tra thông tin trên hệ thống" });
    });

    expect(result.current.isLoading).toBe(true);
    expect(result.current.typingStatus).toBe("Đang kiểm tra thông tin trên hệ thống");
    expect(result.current.messages).toHaveLength(initialCount + 2);
    const streamingMsg = result.current.messages[result.current.messages.length - 1];
    expect(streamingMsg.sender).toBe("agent");
    expect(streamingMsg.text).toBe("Dạ tiệm có hoa tulip vàng giá từ 350.000đ ạ.");
    expect(streamingMsg.citations?.[0].doc_id).toBe("san-pham.md");
    const streamingId = streamingMsg.id;

    // Second intent completes and appends to the same bubble
    act(() => {
      emitPartial?.({
        index: 1,
        handler: "uc03",
        text: "Dạ đơn MM10002 đang giao trong chiều nay ạ.",
        citations: [],
      });
    });

    expect(result.current.messages).toHaveLength(initialCount + 2);
    expect(result.current.messages[result.current.messages.length - 1].id).toBe(streamingId);
    expect(result.current.messages[result.current.messages.length - 1].text).toBe(
      "Dạ tiệm có hoa tulip vàng giá từ 350.000đ ạ.\n\nDạ đơn MM10002 đang giao trong chiều nay ạ."
    );

    // Final `done` arrives and reconciles in-place without duplicating bubbles or paragraphs
    act(() => {
      resolveTurn?.({
        reply: "Dạ tiệm có hoa tulip vàng giá từ 350.000đ ạ.\n\nDạ đơn MM10002 đang giao trong chiều nay ạ.",
        timestamp: "2026-12-24T10:00:00.000Z",
        citations: [{ index: 1, doc_id: "san-pham.md", title: "Danh mục hoa" }],
      });
    });

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.messages).toHaveLength(initialCount + 2);
    const finalMsg = result.current.messages[result.current.messages.length - 1];
    expect(finalMsg.id).toBe(streamingId);
    expect(finalMsg.text).toBe(
      "Dạ tiệm có hoa tulip vàng giá từ 350.000đ ạ.\n\nDạ đơn MM10002 đang giao trong chiều nay ạ."
    );
    expect(finalMsg.citations).toHaveLength(1);
    expect(result.current.typingStatus).toBeNull();
  });

  it("replaces streamed content and clears stale citations when final done returns a safe fallback or holding reply", async () => {
    let emitPartial:
      | ((part: {
          index: number;
          handler: string;
          text: string;
          citations?: { index: number; doc_id: string; title: string }[];
        }) => void)
      | undefined;
    let resolveTurn: ((value: {
      reply: string;
      timestamp: string;
      citations?: { index: number; doc_id: string; title: string }[];
      review_status?: string;
      review_id?: string;
    }) => void) | undefined;

    vi.spyOn(chatService, "sendMessage").mockImplementation(
      (_payload, _signal, _onStatus, onPartial) => {
        emitPartial = onPartial;
        return new Promise((resolve) => {
          resolveTurn = resolve;
        });
      }
    );

    const { result } = renderHook(
      () => useChat({ workspaceId: "moc-mien-florist" }),
      { wrapper: createWrapper() }
    );
    await waitFor(() => expect(result.current.isReady).toBe(true));
    const initialCount = result.current.messages.length;

    act(() => {
      result.current.sendMessage("Hỏi chính sách và kiểm tra đơn");
    });

    await waitFor(() => expect(emitPartial).toBeDefined());

    act(() => {
      emitPartial?.({
        index: 0,
        handler: "uc02",
        text: "Phần trả lời ban đầu.",
        citations: [{ index: 1, doc_id: "chinh-sach.md", title: "Chính sách" }],
      });
    });

    act(() => {
      resolveTurn?.({
        reply: "Dạ em đã ghi nhận ạ. Yêu cầu này cần nhân viên xem lại.",
        timestamp: "2026-12-24T10:01:00.000Z",
        citations: [],
        review_status: "pending",
        review_id: "rev-reconcile-1",
      });
    });

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.messages).toHaveLength(initialCount + 2);
    const finalMsg = result.current.messages[result.current.messages.length - 1];
    expect(finalMsg.text).toBe("Dạ em đã ghi nhận ạ. Yêu cầu này cần nhân viên xem lại.");
    expect(finalMsg.citations).toBeUndefined();
    expect(result.current.pendingReviews).toContain("rev-reconcile-1");
  });
});

describe("useChat SSE push stream and visibility-guarded fallback polling", () => {
  beforeEach(() => {
    window.localStorage.clear();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    vi.spyOn(chatService, "registerWidgetBootstrap").mockImplementation(() => {});
    vi.spyOn(chatService, "getWidgetSession").mockReturnValue({
      workspaceId: WORKSPACE_ID,
      sessionId: "sess-sse-test",
      token: "tok-sse",
    });
    vi.spyOn(chatService, "onWidgetSessionChange").mockReturnValue(() => {});
    vi.spyOn(chatService, "bootstrapWidgetSession").mockResolvedValue(null);
    vi.spyOn(chatService, "fetchNotifications").mockResolvedValue([]);
    vi.spyOn(chatService, "fetchUpdates").mockResolvedValue([]);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    window.localStorage.clear();
  });

  it("does not open SSE or poll when a new widget is minimized with no pending reviews, and opens/closes SSE with widget open state", async () => {
    vi.useFakeTimers();
    let capturedSignal: AbortSignal | undefined;
    let capturedOnOpen: (() => void) | undefined;
    let capturedOnEvent: ((ev: import("@/types").ChatSessionEvent) => void) | undefined;

    const subscribeSpy = vi
      .spyOn(chatService, "subscribeEvents")
      .mockImplementation((_ws, _sid, onEvent, options) => {
        capturedOnEvent = onEvent;
        capturedSignal = options?.signal;
        capturedOnOpen = options?.onOpen;
        return new Promise<void>(() => {});
      });

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });

    await act(async () => {
      await Promise.resolve();
    });

    expect(result.current.isReady).toBe(true);
    expect(result.current.isOpen).toBe(false);
    expect(subscribeSpy).not.toHaveBeenCalled();

    // Advance 30s while minimized -> zero SSE, zero notification/update polling
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(chatService.fetchNotifications).not.toHaveBeenCalled();
    expect(chatService.fetchUpdates).not.toHaveBeenCalled();

    // Expanding widget opens SSE stream
    act(() => {
      result.current.openChat();
    });
    expect(subscribeSpy).toHaveBeenCalledTimes(1);

    // Mark SSE connected -> advance 30s -> zero steady-state polling
    act(() => {
      capturedOnOpen?.();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(chatService.fetchNotifications).not.toHaveBeenCalled();
    expect(chatService.fetchUpdates).not.toHaveBeenCalled();

    // Pushed SSE notification and review_update appear immediately
    act(() => {
      capturedOnEvent?.({
        type: "notification",
        notification_id: "nt-live-1",
        ticket_id: "TK-55",
        text: "Yêu cầu TK-55 đang được xử lý.",
        created_at: "2026-12-24T10:10:00Z",
      });
      capturedOnEvent?.({
        type: "review_update",
        review_id: "rv-live-1",
        reply: "Nhân viên đã duyệt câu trả lời.",
        status: "approved",
        timestamp: "2026-12-24T10:11:00Z",
      });
    });

    expect(result.current.messages.some((m) => m.text === "Yêu cầu TK-55 đang được xử lý.")).toBe(
      true
    );
    expect(result.current.messages.some((m) => m.text === "Nhân viên đã duyệt câu trả lời.")).toBe(
      true
    );

    // Closing widget with no pending reviews aborts and closes the SSE stream
    act(() => {
      result.current.closeChat();
    });
    expect(capturedSignal?.aborted).toBe(true);
  });

  it("triggers visibility-guarded fallback polling on SSE disconnect and stops polling on reconnect", async () => {
    vi.useFakeTimers();
    let capturedOnOpen: (() => void) | undefined;
    let capturedOnError: ((err: unknown) => void) | undefined;

    vi.spyOn(chatService, "subscribeEvents").mockImplementation((_ws, _sid, _onEvent, options) => {
      capturedOnOpen = options?.onOpen;
      capturedOnError = options?.onError;
      return new Promise<void>(() => {});
    });

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });
    await act(async () => {
      await Promise.resolve();
    });

    act(() => {
      result.current.openChat();
    });
    act(() => {
      capturedOnOpen?.();
    });

    // While SSE connected: zero polling
    await act(async () => {
      await vi.advanceTimersByTimeAsync(CHAT_CONSTANTS.NOTIFICATION_POLL_MS * 2);
    });
    expect(chatService.fetchNotifications).not.toHaveBeenCalled();

    // SSE disconnects while tab is hidden -> still zero polling
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "hidden",
    });
    act(() => {
      capturedOnError?.(new Error("stream dropped"));
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(CHAT_CONSTANTS.NOTIFICATION_POLL_MS * 2);
    });
    expect(chatService.fetchNotifications).not.toHaveBeenCalled();

    // Tab becomes visible -> fallback polling fires immediately
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await Promise.resolve();
    });
    expect(chatService.fetchNotifications).toHaveBeenCalledTimes(1);

    // Reconnecting SSE stops periodic fallback polling (only one-shot reconnect catch-up runs)
    act(() => {
      capturedOnOpen?.();
    });
    await act(async () => {
      await Promise.resolve();
    });
    const callsAfterReconnect = vi.mocked(chatService.fetchNotifications).mock.calls.length;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(CHAT_CONSTANTS.NOTIFICATION_POLL_MS * 3);
    });
    expect(chatService.fetchNotifications).toHaveBeenCalledTimes(callsAfterReconnect);
  });

  it("pauses SSE when tab hides, reconnects immediately on visible, and runs catch-up fetches", async () => {
    vi.useFakeTimers();
    const signals: AbortSignal[] = [];
    const onOpens: Array<() => void> = [];

    const subscribeSpy = vi
      .spyOn(chatService, "subscribeEvents")
      .mockImplementation((_ws, _sid, _onEvent, options) => {
        if (options?.signal) signals.push(options.signal);
        if (options?.onOpen) onOpens.push(options.onOpen);
        return new Promise<void>(() => {});
      });

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });
    await act(async () => {
      await Promise.resolve();
    });

    // Open chat and create a pending review so fetchUpdates is also exercised on catch-up
    act(() => {
      result.current.openChat();
    });
    expect(subscribeSpy).toHaveBeenCalledTimes(1);
    act(() => {
      onOpens[0]?.();
    });
    expect(chatService.fetchNotifications).not.toHaveBeenCalled();

    // Hide tab -> aborts active SSE and issues 0 reconnects while hidden
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "hidden",
    });
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(signals[0]?.aborted).toBe(true);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000);
    });
    expect(subscribeSpy).toHaveBeenCalledTimes(1);

    // Show tab -> reconnects immediately and runs catch-up fetchNotifications on onOpen
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await Promise.resolve();
    });
    expect(subscribeSpy).toHaveBeenCalledTimes(2);
    const callsBeforeOnOpen = vi.mocked(chatService.fetchNotifications).mock.calls.length;

    act(() => {
      onOpens[1]?.();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(chatService.fetchNotifications).toHaveBeenCalledTimes(callsBeforeOnOpen + 1);
  });

  it("stops reconnecting SSE on terminal HTTP 401/403 auth errors", async () => {
    vi.useFakeTimers();
    const { SseHttpError } = await import("@/utils/managedSse");

    const subscribeSpy = vi
      .spyOn(chatService, "subscribeEvents")
      .mockImplementation((_ws, _sid, _onEvent, options) => {
        options?.onError?.(new SseHttpError("Unauthorized", 401));
        return Promise.resolve();
      });

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });
    await act(async () => {
      await Promise.resolve();
    });

    act(() => {
      result.current.openChat();
    });
    expect(subscribeSpy).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(120000);
    });
    expect(subscribeSpy).toHaveBeenCalledTimes(1);
  });
});

describe("useChat backend contract alignment (tickets, notifications, reviews, SSE status errors)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.spyOn(chatService, "registerWidgetBootstrap").mockImplementation(() => {});
    vi.spyOn(chatService, "getWidgetSession").mockReturnValue({
      workspaceId: WORKSPACE_ID,
      sessionId: "sess-contract",
      token: "tok-contract",
    });
    vi.spyOn(chatService, "onWidgetSessionChange").mockReturnValue(() => {});
    vi.spyOn(chatService, "bootstrapWidgetSession").mockResolvedValue(null);
    vi.spyOn(chatService, "fetchNotifications").mockResolvedValue([]);
    vi.spyOn(chatService, "fetchUpdates").mockResolvedValue([]);
    vi.spyOn(chatService, "subscribeEvents").mockImplementation(() => new Promise<void>(() => {}));
  });

  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("preserves server message, created_at, ticket_id, and ticket_status in handleSupportTicketCreated and falls back safely when message is empty", async () => {
    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });

    await waitFor(() => {
      expect(result.current.isReady).toBe(true);
    });

    act(() => {
      result.current.handleSupportTicketCreated({
        ticket_id: "TK-777",
        message: "Dạ, yêu cầu bổ sung của anh/chị đã được cập nhật vào phiếu hỗ trợ #TK-777.",
        status: "in_progress",
        created_at: "2026-12-23T11:22:33.000Z",
      });
    });

    const createdMsg = result.current.messages[result.current.messages.length - 1];
    expect(createdMsg.sender).toBe("agent");
    expect(createdMsg.text).toBe(
      "Dạ, yêu cầu bổ sung của anh/chị đã được cập nhật vào phiếu hỗ trợ #TK-777."
    );
    expect(createdMsg.timestamp).toBe("2026-12-23T11:22:33.000Z");
    expect(createdMsg.ticket_id).toBe("TK-777");
    expect(createdMsg.ticket_status).toBe("in_progress");

    // Fallback when res.message is empty
    act(() => {
      result.current.handleSupportTicketCreated({
        ticket_id: "TK-778",
        message: "   ",
        status: "open",
        created_at: "2026-12-23T11:25:00.000Z",
      });
    });

    const fallbackMsg = result.current.messages[result.current.messages.length - 1];
    expect(fallbackMsg.text).toContain("#TK-778");
    expect(fallbackMsg.ticket_id).toBe("TK-778");
    expect(fallbackMsg.ticket_status).toBe("open");
    expect(fallbackMsg.timestamp).toBe("2026-12-23T11:25:00.000Z");
  });

  it("preserves ticket_id on notification messages and review_status on review updates", async () => {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        sessionId: "sess-contract",
        messages: [
          {
            id: "m1",
            sender: "agent",
            text: "Xin chào",
            timestamp: "2026-12-23T10:00:00.000Z",
          },
        ],
        isOpen: true,
        savedAt: Date.now(),
        pendingReviews: ["rev-meta-1"],
        unreadCount: 0,
      })
    );

    vi.spyOn(chatService, "fetchNotifications").mockResolvedValueOnce([
      {
        notification_id: "note-meta-1",
        ticket_id: "TK-901",
        text: "Em đã đổi giờ giao hoa cho anh/chị rồi ạ.",
        created_at: "2026-12-23T10:08:00.000Z",
      },
    ]);
    vi.spyOn(chatService, "fetchUpdates").mockResolvedValueOnce([
      {
        review_id: "rev-meta-1",
        status: "edited",
        reply: "Nhân viên đã chỉnh sửa phản hồi cho anh/chị.",
        timestamp: "2026-12-23T10:09:00.000Z",
      },
    ]);

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });

    await waitFor(() => {
      expect(result.current.messages).toHaveLength(3);
    });

    const reviewMsg = result.current.messages.find((m) =>
      m.text.includes("Nhân viên đã chỉnh sửa")
    );
    const noteMsg = result.current.messages.find((m) =>
      m.text.includes("Em đã đổi giờ giao hoa")
    );
    expect(reviewMsg?.review_status).toBe("edited");
    expect(noteMsg?.ticket_id).toBe("TK-901");
  });

  it("renders status-aware error notices for 429 and 422 stream errors", async () => {
    const rateLimitErr = new Error("Quá giới hạn tốc độ gửi tin.") as Error & { status?: number };
    rateLimitErr.status = 429;
    const validationErr = new Error("Unprocessable") as Error & { status?: number };
    validationErr.status = 422;

    const sendSpy = vi
      .spyOn(chatService, "sendMessage")
      .mockRejectedValueOnce(rateLimitErr)
      .mockRejectedValueOnce(validationErr);

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });

    await waitFor(() => {
      expect(result.current.isReady).toBe(true);
    });

    act(() => {
      result.current.sendMessage("Tin 1");
    });

    await waitFor(() => {
      expect(sendSpy).toHaveBeenCalledTimes(1);
      expect(
        result.current.messages.some(
          (m) => m.sender === "system" && m.variant === "error" && m.text === "Quá giới hạn tốc độ gửi tin."
        )
      ).toBe(true);
    });

    act(() => {
      result.current.sendMessage("Tin 2");
    });

    await waitFor(() => {
      expect(sendSpy).toHaveBeenCalledTimes(2);
      expect(
        result.current.messages.some(
          (m) =>
            m.sender === "system" &&
            m.variant === "error" &&
            m.text.includes("Tin nhắn vượt quá giới hạn tối đa")
        )
      ).toBe(true);
    });
  });
});

describe("useChat streaming performance: callback stability and deferred storage", () => {
  beforeEach(() => {
    window.localStorage.clear();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    vi.spyOn(chatService, "registerWidgetBootstrap").mockImplementation(() => {});
    vi.spyOn(chatService, "getWidgetSession").mockReturnValue({
      workspaceId: WORKSPACE_ID,
      sessionId: "sess-stream-perf",
      token: "tok-stream",
    });
    vi.spyOn(chatService, "onWidgetSessionChange").mockReturnValue(() => {});
    vi.spyOn(chatService, "bootstrapWidgetSession").mockResolvedValue(null);
    vi.spyOn(chatService, "fetchNotifications").mockResolvedValue([]);
    vi.spyOn(chatService, "fetchUpdates").mockResolvedValue([]);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    window.localStorage.clear();
  });

  it("persists sending user message immediately, skips synchronous localStorage writes per intermediate chunk, and writes once on completion", async () => {
    let emitPartial:
      | ((part: {
          index: number;
          handler: string;
          text: string;
          citations?: { index: number; doc_id: string; title: string }[];
        }) => void)
      | undefined;
    let resolveTurn:
      | ((value: {
          reply: string;
          timestamp: string;
        }) => void)
      | undefined;

    vi.spyOn(chatService, "sendMessage").mockImplementation(
      (_payload, _signal, _onStatus, onPartial) => {
        emitPartial = onPartial;
        return new Promise((resolve) => {
          resolveTurn = resolve;
        });
      }
    );

    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });
    await waitFor(() => expect(result.current.isReady).toBe(true));

    setItemSpy.mockClear();

    // Sending user message must persist immediately with status: "sending" so reload restores retry state
    act(() => {
      result.current.sendMessage("Kiểm tra đơn MM10002");
    });

    await waitFor(() => expect(emitPartial).toBeDefined());
    expect(setItemSpy).toHaveBeenCalledTimes(1);
    const restoredBeforeStream = loadChatSession(WORKSPACE_ID);
    const persistedUserMsg = restoredBeforeStream?.messages.find(
      (m) => m.sender === "user" && m.text === "Kiểm tra đơn MM10002"
    );
    expect(persistedUserMsg?.status).toBe("error");

    // Intermediate streaming chunks must perform zero synchronous localStorage writes
    setItemSpy.mockClear();

    act(() => {
      emitPartial?.({ index: 0, handler: "uc02", text: "Phần 1." });
    });
    act(() => {
      emitPartial?.({ index: 1, handler: "uc03", text: "Phần 2." });
    });
    act(() => {
      emitPartial?.({ index: 2, handler: "uc03", text: "Phần 3." });
    });

    expect(setItemSpy).toHaveBeenCalledTimes(0);

    // Completing the stream flushes exactly once with the final reply
    act(() => {
      resolveTurn?.({
        reply: "Phần 1.\n\nPhần 2.\n\nPhần 3.",
        timestamp: "2026-12-24T12:00:00.000Z",
      });
    });

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(setItemSpy).toHaveBeenCalledTimes(1);

    const restoredAfterDone = loadChatSession(WORKSPACE_ID);
    expect(
      restoredAfterDone?.messages[restoredAfterDone.messages.length - 1]?.text
    ).toBe("Phần 1.\n\nPhần 2.\n\nPhần 3.");
  });

  it("keeps sendMessage and retryMessage callback identities stable across streaming chunks and retries failed messages accurately", async () => {
    let emitPartial:
      | ((part: { index: number; handler: string; text: string }) => void)
      | undefined;
    let resolveTurn: ((value: { reply: string; timestamp: string }) => void) | undefined;

    const sendSpy = vi
      .spyOn(chatService, "sendMessage")
      .mockImplementationOnce((_payload, _signal, _onStatus, onPartial) => {
        emitPartial = onPartial;
        return new Promise((resolve) => {
          resolveTurn = resolve;
        });
      })
      .mockRejectedValueOnce(new Error("Temporary network error"))
      .mockResolvedValueOnce({
        reply: "Đã gửi lại thành công ạ.",
        timestamp: "2026-12-24T12:05:00.000Z",
      });

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });
    await waitFor(() => expect(result.current.isReady).toBe(true));

    const initialSendMessage = result.current.sendMessage;
    const initialRetryMessage = result.current.retryMessage;

    act(() => {
      result.current.sendMessage("Câu hỏi streaming");
    });
    await waitFor(() => expect(emitPartial).toBeDefined());
    expect(result.current.sendMessage).toBe(initialSendMessage);
    expect(result.current.retryMessage).toBe(initialRetryMessage);

    act(() => {
      emitPartial?.({ index: 0, handler: "uc02", text: "Đoạn 1" });
    });
    expect(result.current.sendMessage).toBe(initialSendMessage);
    expect(result.current.retryMessage).toBe(initialRetryMessage);

    act(() => {
      emitPartial?.({ index: 1, handler: "uc02", text: "Đoạn 2" });
    });
    expect(result.current.sendMessage).toBe(initialSendMessage);
    expect(result.current.retryMessage).toBe(initialRetryMessage);

    act(() => {
      resolveTurn?.({
        reply: "Đoạn 1\n\nĐoạn 2",
        timestamp: "2026-12-24T12:01:00.000Z",
      });
    });
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.sendMessage).toBe(initialSendMessage);
    expect(result.current.retryMessage).toBe(initialRetryMessage);

    // Send a second message that fails, then retry using the stable callback
    act(() => {
      result.current.sendMessage("Tin nhắn cần thử lại");
    });
    await waitFor(() => {
      expect(
        result.current.messages.some(
          (m) => m.sender === "user" && m.text === "Tin nhắn cần thử lại" && m.status === "error"
        )
      ).toBe(true);
    });
    expect(result.current.retryMessage).toBe(initialRetryMessage);

    const failedMsg = result.current.messages.find(
      (m) => m.sender === "user" && m.status === "error"
    )!;

    act(() => {
      initialRetryMessage(failedMsg.id);
    });

    await waitFor(() => {
      expect(result.current.messages.some((m) => m.text === "Đã gửi lại thành công ạ.")).toBe(true);
    });
    expect(sendSpy).toHaveBeenCalledTimes(3);
    expect(sendSpy.mock.calls[2][0].message).toBe("Tin nhắn cần thử lại");
    expect(result.current.messages.some((m) => m.id === failedMsg.id)).toBe(false);
    expect(result.current.messages.some((m) => m.sender === "system" && m.variant === "error")).toBe(
      false
    );
  });

  it("flushes deferred streaming writes on pagehide, visibilitychange to hidden, and hook unmount", async () => {
    let emitPartial:
      | ((part: { index: number; handler: string; text: string }) => void)
      | undefined;

    vi.spyOn(chatService, "sendMessage").mockImplementation(
      (_payload, _signal, _onStatus, onPartial) => {
        emitPartial = onPartial;
        return new Promise(() => {});
      }
    );

    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");

    const { result, unmount } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });
    await waitFor(() => expect(result.current.isReady).toBe(true));

    act(() => {
      result.current.sendMessage("Hỏi đang stream");
    });
    await waitFor(() => expect(emitPartial).toBeDefined());

    setItemSpy.mockClear();

    // Stream chunk 1 -> deferred (0 writes), then pagehide flushes immediately
    act(() => {
      emitPartial?.({ index: 0, handler: "uc02", text: "Nội dung trước pagehide." });
    });
    expect(setItemSpy).toHaveBeenCalledTimes(0);

    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    expect(setItemSpy).toHaveBeenCalledTimes(1);
    expect(loadChatSession(WORKSPACE_ID)?.messages.at(-1)?.text).toBe("Nội dung trước pagehide.");

    // Stream chunk 2 -> deferred (0 writes), then visibilitychange -> hidden flushes immediately
    setItemSpy.mockClear();
    act(() => {
      emitPartial?.({ index: 1, handler: "uc03", text: "Nội dung trước hidden." });
    });
    expect(setItemSpy).toHaveBeenCalledTimes(0);

    act(() => {
      Object.defineProperty(document, "visibilityState", {
        configurable: true,
        value: "hidden",
      });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(setItemSpy).toHaveBeenCalledTimes(1);
    expect(loadChatSession(WORKSPACE_ID)?.messages.at(-1)?.text).toBe(
      "Nội dung trước pagehide.\n\nNội dung trước hidden."
    );

    // Stream chunk 3 -> deferred (0 writes), then unmount flushes immediately
    setItemSpy.mockClear();
    act(() => {
      emitPartial?.({ index: 2, handler: "uc03", text: "Nội dung trước unmount." });
    });
    expect(setItemSpy).toHaveBeenCalledTimes(0);

    unmount();
    expect(setItemSpy).toHaveBeenCalledTimes(1);
    expect(loadChatSession(WORKSPACE_ID)?.messages.at(-1)?.text).toBe(
      "Nội dung trước pagehide.\n\nNội dung trước hidden.\n\nNội dung trước unmount."
    );
  });

  it("flushes immediately on interruptAnswer and startNewChat and cancels stale debounce timers", async () => {
    vi.useFakeTimers();
    let emitPartial:
      | ((part: { index: number; handler: string; text: string }) => void)
      | undefined;

    vi.spyOn(chatService, "sendMessage").mockImplementation(
      (_payload, signal, _onStatus, onPartial) => {
        emitPartial = onPartial;
        return new Promise((_resolve, reject) => {
          signal?.addEventListener("abort", () => {
            const err = new Error("Aborted");
            err.name = "AbortError";
            reject(err);
          });
        });
      }
    );

    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");

    const { result } = renderHook(() => useChat({ workspaceId: WORKSPACE_ID }), {
      wrapper: createWrapper(),
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(result.current.isReady).toBe(true);

    // 1. interruptAnswer mid-stream flushes stop notice immediately without stale debounce writes
    act(() => {
      result.current.sendMessage("Câu hỏi sẽ dừng");
    });
    await act(async () => {
      await Promise.resolve();
    });

    setItemSpy.mockClear();
    act(() => {
      emitPartial?.({ index: 0, handler: "uc02", text: "Phần trả lời dở dang." });
    });
    expect(setItemSpy).toHaveBeenCalledTimes(0);

    act(() => {
      result.current.interruptAnswer();
    });
    expect(loadChatSession(WORKSPACE_ID)?.messages.at(-1)?.text).toBe("Đã dừng trả lời.");

    setItemSpy.mockClear();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(setItemSpy).toHaveBeenCalledTimes(0);

    // 2. startNewChat mid-stream flushes new session immediately and cancels stale debounce timer
    act(() => {
      result.current.sendMessage("Câu hỏi trước khi tạo chat mới");
    });
    await act(async () => {
      await Promise.resolve();
    });

    setItemSpy.mockClear();
    act(() => {
      emitPartial?.({ index: 0, handler: "uc02", text: "Phần trả lời phiên cũ." });
    });
    expect(setItemSpy).toHaveBeenCalledTimes(0);

    act(() => {
      result.current.startNewChat();
    });
    const newSessionId = result.current.sessionId;
    expect(loadChatSession(WORKSPACE_ID)?.sessionId).toBe(newSessionId);

    setItemSpy.mockClear();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(setItemSpy).toHaveBeenCalledTimes(0);
    expect(loadChatSession(WORKSPACE_ID)?.sessionId).toBe(newSessionId);
  });
});
