"use client";

import { useState, useCallback } from "react";
import { ChatMessage, ChatRequestPayload } from "@/types";
import { chatService } from "@/services/chatService";
import { ENV } from "@/config/env";

interface UseChatOptions {
  workspaceId?: string;
  initialSessionId?: string;
}

export function useChat({
  workspaceId = ENV.DEFAULT_WORKSPACE_ID,
  initialSessionId,
}: UseChatOptions = {}) {
  const [sessionId] = useState<string>(
    initialSessionId || `session-${Date.now()}`
  );
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [isEscalated, setIsEscalated] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const sendMessage = useCallback(
    async (text: string) => {
      const trimmed = text.trim();
      if (!trimmed || isLoading) return;

      const userMsg: ChatMessage = {
        id: `user-${Date.now()}`,
        sender: "user",
        text: trimmed,
        timestamp: new Date().toLocaleTimeString(),
      };

      setMessages((prev) => [...prev, userMsg]);
      setIsLoading(true);
      setError(null);

      try {
        const payload: ChatRequestPayload = {
          workspace_id: workspaceId,
          session_id: sessionId,
          message: trimmed,
        };

        const response = await chatService.sendMessage(payload);

        const agentMsg: ChatMessage = {
          id: `agent-${Date.now()}`,
          sender: "agent",
          text: response.reply,
          timestamp: new Date(response.timestamp).toLocaleTimeString(),
        };

        setMessages((prev) => [...prev, agentMsg]);
      } catch (err: any) {
        setError(err.message || "Failed to deliver message.");
        const errorMsg: ChatMessage = {
          id: `err-${Date.now()}`,
          sender: "system",
          text: "System could not deliver your message. Please try again.",
          timestamp: new Date().toLocaleTimeString(),
        };
        setMessages((prev) => [...prev, errorMsg]);
      } finally {
        setIsLoading(false);
      }
    },
    [workspaceId, sessionId, isLoading]
  );

  const requestHumanEscalation = useCallback(() => {
    setIsEscalated(true);
    const systemNotice: ChatMessage = {
      id: `sys-${Date.now()}`,
      sender: "system",
      text: "Transferring you to a human agent... An operator will join shortly.",
      timestamp: new Date().toLocaleTimeString(),
    };
    setMessages((prev) => [...prev, systemNotice]);
  }, []);

  return {
    workspaceId,
    sessionId,
    messages,
    isLoading,
    isEscalated,
    error,
    sendMessage,
    requestHumanEscalation,
  };
}
