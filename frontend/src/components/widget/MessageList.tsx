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
      className="flex-1 space-y-3.5 overflow-y-auto overscroll-contain bg-[#FBF9F4] px-4 py-4"
    >
      {messages.length === 0 ? (
        <div className="flex h-full flex-col items-center justify-center gap-2 text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-full bg-[var(--widget-accent-soft)] text-[var(--widget-accent)]">
            <svg
              className="h-5 w-5"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={1.7}
              aria-hidden="true"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M8 10.5h8m-8 4h5m-8.5 5.5l1.6-3.2A8.5 8.5 0 1119.5 12a8.5 8.5 0 01-8.5 8.5H4.5v-.5z"
              />
            </svg>
          </div>
          <p className="max-w-[220px] text-xs leading-relaxed text-[#6F695F]">
            {UI_TEXT.EMPTY_CHAT}
          </p>
        </div>
      ) : (
        messages.map((msg) => <MessageBubble key={msg.id} message={msg} />)
      )}
      {isLoading && <TypingIndicator />}
    </div>
  );
}