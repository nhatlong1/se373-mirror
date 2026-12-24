import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { chatService } from "@/services/chatService";
import { loadChatSession, saveChatSession } from "@/services/chatStorage";
import { useChat } from "./useChat";

function createWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: {
      mutations: { retry: false },
    },
  });
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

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
});
