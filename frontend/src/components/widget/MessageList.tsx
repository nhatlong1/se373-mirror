"use client";

import React from "react";
import { ChatMessage } from "@/types";
import { UI_TEXT } from "@/config/constants";
import { useAutoScroll } from "@/hooks/useAutoScroll";
import { MessageBubble } from "./MessageBubble";
import { TypingIndicator } from "./TypingIndicator";

interface MessageListProps {
  messages: ChatMessage[];
  isLoading: boolean;
}

/**
 * Message list with automatic scroll-to-bottom behavior.
 * Typing indicator nằm trong vùng cuộn nên cũng được cuộn tới.
 */
export function MessageList({ messages, isLoading }: MessageListProps) {
  const listRef = useAutoScroll<HTMLDivElement>([messages, isLoading]);

  return (
    <div
      ref={listRef}
      role="log"
      aria-live="polite"
      aria-label={UI_TEXT.CHAT_LOG_LABEL}
      className="flex-1 overflow-y-auto overscroll-contain p-4 space-y-3"
    >
      {messages.length === 0 ? (
        <div className="h-full flex items-center justify-center text-center text-xs text-zinc-400">
          {UI_TEXT.LOADING_CHAT}
        </div>
      ) : (
        messages.map((msg) => <MessageBubble key={msg.id} message={msg} />)
      )}
      {isLoading && <TypingIndicator />}
    </div>
  );
}
