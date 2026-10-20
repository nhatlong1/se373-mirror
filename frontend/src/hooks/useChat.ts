"use client";

import { useState, useCallback, useEffect, useMemo } from "react";
import { ChatMessage, ChatRequestPayload, MessageSender } from "@/types";
import { chatService } from "@/services/chatService";
import { ENV } from "@/config/env";
import {
  CHAT_CONSTANTS,
  CHAT_TEXT,
  buildEscalationMessage,
  buildWelcomeMessage,
} from "@/config/constants";
import { getWorkspaceProfile } from "@/config/workspaces";
import { loadChatSession, saveChatSession } from "@/lib/chatStorage";
import { createId } from "@/lib/utils";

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
 * Toàn bộ trạng thái của widget: phiên chat, tin nhắn, đóng/mở, đang gửi.
 * Phiên được lưu vào sessionStorage theo workspace nên tải lại trang vẫn còn.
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
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // Khôi phục phiên cũ, hoặc tạo phiên mới kèm lời chào đầu.
  // Phải làm trong useEffect (chạy sau khi trình duyệt "tiếp quản" trang): server không có
  // sessionStorage, nếu đọc ngay lúc render thì HTML của server và của trình duyệt sẽ khác nhau.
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

  // Lưu lại mỗi khi phiên thay đổi — chỉ sau khi khôi phục xong, để không ghi đè phiên cũ bằng mảng rỗng
  useEffect(() => {
    if (!isReady) return;
    saveChatSession(resolvedWorkspaceId, { sessionId, messages, isOpen });
  }, [isReady, resolvedWorkspaceId, sessionId, messages, isOpen]);

  const sendMessage = useCallback(
    async (text: string) => {
      const trimmed = text.trim().slice(0, CHAT_CONSTANTS.MAX_MESSAGE_LENGTH);
      if (!trimmed || isLoading || !isReady) return;

      setMessages((prev) => [...prev, createMessage("user", trimmed)]);
      setIsLoading(true);
      setError(null);

      try {
        const payload: ChatRequestPayload = {
          workspace_id: resolvedWorkspaceId,
          session_id: sessionId,
          message: trimmed,
        };

        const response = await chatService.sendMessage(payload);
        setMessages((prev) => [
          ...prev,
          createMessage("agent", response.reply, response.timestamp),
        ]);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
        setMessages((prev) => [...prev, createMessage("system", CHAT_TEXT.SEND_ERROR)]);
      } finally {
        setIsLoading(false);
      }
    },
    [resolvedWorkspaceId, sessionId, isLoading, isReady]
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

  return {
    workspace,
    workspaceId: resolvedWorkspaceId,
    sessionId,
    messages,
    isOpen,
    isReady,
    isLoading,
    error,
    sendMessage,
    requestHumanEscalation,
    openChat,
    closeChat,
  };
}
