"use client";

import { useState, useCallback, useEffect, useMemo } from "react";
import { ChatMessage, ChatRequestPayload, MessageSender, QuickMenuItem } from "@/types";
import { ENV } from "@/config/env";
import {
  CHAT_CONSTANTS,
  CHAT_TEXT,
  buildWelcomeMessage,
} from "@/config/constants";
import { PublicProfileOverride, getWorkspaceProfile, withPublicProfile } from "@/config/workspaces";
import { chatService } from "@/services/chatService";
import { loadChatSession, saveChatSession } from "@/services/chatStorage";
import { createId } from "@/utils";
import { useSendMessage } from "./useSendMessage";

interface UseChatOptions {
  workspaceId?: string;
  initialSessionId?: string;
  profileOverride?: PublicProfileOverride;
}

function createMessage(sender: MessageSender, text: string, timestamp?: string): ChatMessage {
  const isValidTime = timestamp !== undefined && !Number.isNaN(Date.parse(timestamp));
  return {
    id: createId(),
    sender,
    text,
    timestamp: isValidTime ? timestamp : new Date().toISOString(),
  };
}

/**
 * Toàn bộ trạng thái của widget: phiên chat, tin nhắn, đóng/mở.
 * Trạng thái gửi tin nhắn (loading, success, error) được quản lý hoàn toàn
 * bởi TanStack Query mutation hook (`useSendMessage`).
 * The session is saved in localStorage per workspace, so it survives reloads and closing the tab (W3).
 */
export function useChat({ workspaceId, initialSessionId, profileOverride }: UseChatOptions = {}) {
  // Thiếu hoặc rỗng workspace_id → dùng workspace mặc định trong biến môi trường
  const resolvedWorkspaceId = workspaceId || ENV.DEFAULT_WORKSPACE_ID;
  // Built-in profile + what the owner set on the portal (greeting, name, hotline). Keyed by the JSON so a
  // new object with the same content does not restart the session effect below.
  const overrideKey = JSON.stringify(profileOverride ?? {});
  const workspace = useMemo(
    () => withPublicProfile(getWorkspaceProfile(resolvedWorkspaceId), JSON.parse(overrideKey)),
    [resolvedWorkspaceId, overrideKey]
  );

  const [sessionId, setSessionId] = useState<string>("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isOpen, setIsOpen] = useState<boolean>(false);
  // false cho tới khi đã khôi phục (hoặc tạo mới) phiên trên trình duyệt
  const [isReady, setIsReady] = useState<boolean>(false);
  // Các lượt đang chờ nhân viên duyệt: còn thì widget hỏi backend định kỳ để nhận câu trả lời cuối
  const [pendingReviews, setPendingReviews] = useState<string[]>([]);
  // Trạng thái modal gửi yêu cầu hỗ trợ tạo ticket (W4)
  const [supportModalOpen, setSupportModalOpen] = useState<boolean>(false);

  // TanStack Query handles loading, success, and error lifecycle when calling the service API
  const sendMessageMutation = useSendMessage({
    onSuccess: (response) => {
      setMessages((prev) => [
        ...prev,
        createMessage("agent", response.reply, response.timestamp),
      ]);
      const reviewId = response.review_id;
      if (response.review_status === "pending" && reviewId) {
        setPendingReviews((prev) => (prev.includes(reviewId) ? prev : [...prev, reviewId]));
      }
    },
    onError: () => {
      setMessages((prev) => [...prev, createMessage("system", CHAT_TEXT.SEND_ERROR)]);
    },
  });

  // W3: Khôi phục phiên cũ khi tải lại (reload), hoặc tạo phiên mới kèm lời chào đầu.
  useEffect(() => {
    const saved = loadChatSession(resolvedWorkspaceId);
    if (saved && (!initialSessionId || saved.sessionId === initialSessionId)) {
      setSessionId(saved.sessionId);
      setMessages(saved.messages);
      setIsOpen(saved.isOpen);
    } else {
      const newId = initialSessionId || createId();
      setSessionId(newId);
      const welcome = createMessage("agent", buildWelcomeMessage(workspace));
      setMessages([welcome]);
      setIsOpen(false);
      saveChatSession(resolvedWorkspaceId, {
        sessionId: newId,
        messages: [welcome],
        isOpen: false,
      });
    }
    setIsReady(true);
  }, [resolvedWorkspaceId, initialSessionId, workspace]);

  // UC-04: nhân viên đổi trạng thái ticket → backend xếp sẵn một câu thông báo cho phiên này.
  useEffect(() => {
    if (!isReady || !sessionId || ENV.USE_MOCK) return;
    let cancelled = false;
    const poll = async () => {
      const notes = await chatService.fetchNotifications(resolvedWorkspaceId, sessionId);
      if (cancelled || notes.length === 0) return;
      setMessages((prev) => [
        ...prev,
        ...notes.map((n) => createMessage("agent", n.text, n.created_at)),
      ]);
    };
    poll();
    const timer = setInterval(poll, CHAT_CONSTANTS.NOTIFICATION_POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [isReady, sessionId, resolvedWorkspaceId]);

  // W3: Lưu lại mỗi khi phiên thay đổi (survives reloads)
  useEffect(() => {
    if (!isReady) return;
    saveChatSession(resolvedWorkspaceId, { sessionId, messages, isOpen });
  }, [isReady, resolvedWorkspaceId, sessionId, messages, isOpen]);

  // Hỏi backend các câu trả lời nhân viên đã duyệt, chỉ khi còn lượt đang chờ
  useEffect(() => {
    if (!isReady || !sessionId || pendingReviews.length === 0) return;
    const timer = setInterval(async () => {
      try {
        const updates = await chatService.fetchUpdates(resolvedWorkspaceId, sessionId);
        if (updates.length === 0) return;
        setMessages((prev) => [
          ...prev,
          ...updates.map((u) => createMessage("agent", u.reply, u.timestamp)),
        ]);
        const done = new Set(updates.map((u) => u.review_id));
        setPendingReviews((prev) => prev.filter((id) => !done.has(id)));
      } catch {
        // Mạng chập chờn: lần hỏi sau thử lại, không báo lỗi cho khách
      }
    }, CHAT_CONSTANTS.REVIEW_POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [isReady, sessionId, resolvedWorkspaceId, pendingReviews.length]);

  const sendMessage = useCallback(
    (text: string) => {
      const trimmed = text.trim().slice(0, CHAT_CONSTANTS.MAX_MESSAGE_LENGTH);
      if (!trimmed || sendMessageMutation.isPending || !isReady) return;

      // Optimistically display the user's message immediately
      setMessages((prev) => [...prev, createMessage("user", trimmed)]);

      const payload: ChatRequestPayload = {
        workspace_id: resolvedWorkspaceId,
        session_id: sessionId,
        message: trimmed,
      };

      // TanStack Query executes the service call and transitions states (loading -> success / error)
      sendMessageMutation.mutate(payload);
    },
    [resolvedWorkspaceId, sessionId, isReady, sendMessageMutation]
  );

  // W2 Popup Telegram: Xử lý chọn nút trả lời fix cứng (trả lời ngay, không qua regex phân tích)
  const selectQuickMenuItem = useCallback(
    (item: QuickMenuItem) => {
      if (!isReady || sendMessageMutation.isPending) return;
      if (item.action === "open_support_ticket") {
        setSupportModalOpen(true);
        return;
      }
      if (item.answer) {
        setMessages((prev) => [
          ...prev,
          createMessage("user", item.label),
          createMessage("agent", item.answer!),
        ]);
        return;
      }
      if (item.action === "ask_agent") {
        sendMessage(item.agentPrompt || item.label);
      }
    },
    [isReady, sendMessageMutation.isPending, sendMessage]
  );

  // W4: Nút Gặp nhân viên mở form yêu cầu hỗ trợ tạo ticket
  const requestHumanEscalation = useCallback(() => {
    setSupportModalOpen(true);
  }, []);

  // Xử lý sau khi tạo ticket thành công (W4)
  const handleSupportTicketCreated = useCallback(
    (ticketId: string, phone: string, summary: string) => {
      const maskedPhone =
        phone.length >= 7
          ? `${phone.slice(0, 4)} xxx ${phone.slice(-3)}`
          : phone;
      const confirmNotice = createMessage(
        "agent",
        `Dạ, em đã chuyển yêu cầu của anh/chị thành phiếu hỗ trợ #${ticketId} ("${summary}"). Nhân viên CSKH sẽ liên hệ lại qua SĐT ${maskedPhone} trong thời gian sớm nhất ạ!`
      );
      setMessages((prev) => [...prev, confirmNotice]);
    },
    []
  );

  // W3: Khởi tạo phiên mới khi khách hàng muốn xóa lịch sử cũ
  const startNewChat = useCallback(() => {
    const newId = createId();
    setSessionId(newId);
    const welcome = createMessage("agent", buildWelcomeMessage(workspace));
    setMessages([welcome]);
    saveChatSession(resolvedWorkspaceId, {
      sessionId: newId,
      messages: [welcome],
      isOpen: true,
    });
  }, [workspace, resolvedWorkspaceId]);

  const openChat = useCallback(() => setIsOpen(true), []);
  const closeChat = useCallback(() => setIsOpen(false), []);

  const errorMessage = sendMessageMutation.error
    ? sendMessageMutation.error instanceof Error
      ? sendMessageMutation.error.message
      : String(sendMessageMutation.error)
    : null;

  return {
    workspace,
    workspaceId: resolvedWorkspaceId,
    sessionId,
    messages,
    isOpen,
    isReady,
    // States managed by TanStack Query:
    isLoading: sendMessageMutation.isPending, // loading state (đang gửi/chờ phản hồi)
    isPending: sendMessageMutation.isPending,
    isSuccess: sendMessageMutation.isSuccess, // success state (gọi API thành công)
    isError: sendMessageMutation.isError,     // error state (gọi API thành công/thất bại)
    error: errorMessage,
    mutationError: sendMessageMutation.error,
    status: sendMessageMutation.status,       // 'idle' | 'pending' | 'error' | 'success'
    data: sendMessageMutation.data,           // latest API response payload
    resetError: sendMessageMutation.reset,    // helper to reset mutation state
    sendMessage,
    selectQuickMenuItem,
    requestHumanEscalation,
    openChat,
    closeChat,
    startNewChat,
    supportModalOpen,
    setSupportModalOpen,
    handleSupportTicketCreated,
    sendMessageMutation,
    pendingReviews,
  };
}
