"use client";

import { useState, useCallback, useEffect, useMemo } from "react";
import { ChatMessage, ChatRequestPayload, MessageSender } from "@/types";
import { ENV } from "@/config/env";
import {
  CHAT_CONSTANTS,
  CHAT_TEXT,
  buildEscalationMessage,
  buildWelcomeMessage,
} from "@/config/constants";
import { getWorkspaceProfile } from "@/config/workspaces";
import { chatService } from "@/services/chatService";
import { loadChatSession, saveChatSession } from "@/services/chatStorage";
import { createId } from "@/utils";
import { useSendMessage } from "./useSendMessage";

interface UseChatOptions {
  workspaceId?: string;
  initialSessionId?: string;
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
 * The session is saved in localStorage per workspace, so it survives reloads and closing the tab.
 */
export function useChat({ workspaceId, initialSessionId }: UseChatOptions = {}) {
  // Thiếu hoặc rỗng workspace_id → dùng workspace mặc định trong biến môi trường
  const resolvedWorkspaceId = workspaceId || ENV.DEFAULT_WORKSPACE_ID;
  const workspace = useMemo(
    () => getWorkspaceProfile(resolvedWorkspaceId),
    [resolvedWorkspaceId]
  );

  const [sessionId, setSessionId] = useState<string>("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isOpen, setIsOpen] = useState<boolean>(false);
  // false cho tới khi đã khôi phục (hoặc tạo mới) phiên trên trình duyệt
  const [isReady, setIsReady] = useState<boolean>(false);
  // Các lượt đang chờ nhân viên duyệt: còn thì widget hỏi backend định kỳ để nhận câu trả lời cuối
  const [pendingReviews, setPendingReviews] = useState<string[]>([]);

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

  // Khôi phục phiên cũ, hoặc tạo phiên mới kèm lời chào đầu.
  // Phải làm trong useEffect (chạy sau khi trình duyệt "tiếp quản" trang): server không có
  // localStorage, nếu đọc ngay lúc render thì HTML của server và của trình duyệt sẽ khác nhau.
  useEffect(() => {
    const saved = loadChatSession(resolvedWorkspaceId);
    if (saved && (!initialSessionId || saved.sessionId === initialSessionId)) {
      setSessionId(saved.sessionId);
      setMessages(saved.messages);
      setIsOpen(saved.isOpen);
    } else {
      setSessionId(initialSessionId || createId());
      setMessages([createMessage("agent", buildWelcomeMessage(workspace))]);
      setIsOpen(false);
    }
    setIsReady(true);
  }, [resolvedWorkspaceId, initialSessionId, workspace]);

  // UC-04: nhân viên đổi trạng thái ticket → backend xếp sẵn một câu thông báo cho phiên này.
  // Widget hỏi định kỳ và hiện câu đó như tin của trợ lý (bản mock không hỏi).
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

  // Lưu lại mỗi khi phiên thay đổi — chỉ sau khi khôi phục xong, để không ghi đè phiên cũ bằng mảng rỗng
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

  // Chưa có chuyển giao thật (nhóm không làm UC-05): hiện cách liên hệ nhân viên của đúng workspace.
  // Bấm liên tục thì không lặp lại câu vừa hiện.
  const requestHumanEscalation = useCallback(() => {
    const notice = buildEscalationMessage(workspace);
    setMessages((prev) =>
      prev[prev.length - 1]?.text === notice ? prev : [...prev, createMessage("agent", notice)]
    );
  }, [workspace]);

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
    isError: sendMessageMutation.isError,     // error state (gọi API thất bại)
    error: errorMessage,
    mutationError: sendMessageMutation.error,
    status: sendMessageMutation.status,       // 'idle' | 'pending' | 'error' | 'success'
    data: sendMessageMutation.data,           // latest API response payload
    resetError: sendMessageMutation.reset,    // helper to reset mutation state
    sendMessage,
    requestHumanEscalation,
    openChat,
    closeChat,
    sendMessageMutation,
    pendingReviews,
  };
}
