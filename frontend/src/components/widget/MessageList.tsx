"use client";
import { MessageCircle } from "lucide-react";

import React from "react";
import { ChatMessage } from "@/types";
import { UI_TEXT } from "@/config/constants";
import { useAutoScroll } from "@/hooks/useAutoScroll";
import { MessageBubble } from "./MessageBubble";
import { TypingIndicator } from "./TypingIndicator";

interface MessageListProps {
  messages: ChatMessage[];
  isLoading: boolean;
  typingStatus?: string | null;
  assistantName?: string;
  onConfirmAction?: (actionText: string) => void;
  onRetryMessage?: (messageId: string) => void;
}

/**
 * Message list with automatic scroll-to-bottom behavior.
 * Typing indicator nằm trong vùng cuộn nên cũng được cuộn tới.
 */
export function MessageList({
  messages,
  isLoading,
  typingStatus,
  assistantName,
  onConfirmAction,
  onRetryMessage,
}: MessageListProps) {
  const listRef = useAutoScroll<HTMLDivElement>([messages, isLoading]);
  let latestAgentMessageIndex = -1;
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    if (messages[i].sender === "agent") {
      latestAgentMessageIndex = i;
      break;
    }
  }

  return (
    <div
      ref={listRef}
      role="log"
      aria-live="polite"
      aria-label={UI_TEXT.CHAT_LOG_LABEL}
      className="flex-1 space-y-3.5 overflow-y-auto overscroll-contain bg-[var(--w-bg)] px-4 py-4"
    >
      {messages.length === 0 ? (
        <div className="flex h-full flex-col items-center justify-center gap-2 text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-full bg-[var(--widget-accent-soft)] text-[var(--w-accent-ink)]">
            <MessageCircle className="h-5 w-5" strokeWidth={1.7} aria-hidden="true" />
          </div>
          <p className="max-w-[220px] text-xs leading-relaxed text-[var(--w-ink-mute)]">
            {UI_TEXT.EMPTY_CHAT}
          </p>
        </div>
      ) : (
        messages.map((msg, idx) => {
          const isLatestAgent = idx === latestAgentMessageIndex;
          const hasPendingConfirmation = isLatestAgent && Boolean(msg.awaiting_confirmation);
          return (
            <MessageBubble
              key={msg.id}
              message={msg}
              assistantName={assistantName}
              isLatest={isLatestAgent}
              isSubmitting={hasPendingConfirmation ? isLoading : false}
              onConfirmAction={onConfirmAction}
              onRetryMessage={onRetryMessage}
            />
          );
        })
      )}
      {isLoading && <TypingIndicator statusText={typingStatus} />}
    </div>
  );
}