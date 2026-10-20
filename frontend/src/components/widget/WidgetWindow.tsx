"use client";

import React from "react";
import { WidgetHeader } from "./WidgetHeader";
import { AiNoticeBanner } from "./AiNoticeBanner";
import { MessageList } from "./MessageList";
import { ChatInput } from "./ChatInput";
import { TypingIndicator } from "./TypingIndicator";

interface WidgetWindowProps {
  chatState: ReturnType<typeof import("@/hooks/useChat").useChat>;
  onMinimize: () => void;
}

/**
 * Chat window container encapsulating header, AI notice banner,
 * message list, typing indicator, and input area.
 */
export function WidgetWindow({ chatState, onMinimize }: WidgetWindowProps) {
  const { messages, isLoading, isEscalated, sendMessage, requestHumanEscalation } = chatState;

  return (
    <div className="w-full max-w-[400px] h-[580px] bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-2xl flex flex-col overflow-hidden">
      <WidgetHeader
        title="BizCare Support"
        isOnline={true}
        onMinimize={onMinimize}
        onTalkToHuman={requestHumanEscalation}
        isEscalated={isEscalated}
      />
      <AiNoticeBanner />
      <MessageList messages={messages} />
      {isLoading && <TypingIndicator />}
      <ChatInput onSend={sendMessage} disabled={isLoading} />
    </div>
  );
}
