"use client";

import React from "react";
import { UI_TEXT } from "@/config/constants";
import { cn } from "@/lib/utils";
import { WidgetHeader } from "./WidgetHeader";
import { AiNoticeBanner } from "./AiNoticeBanner";
import { MessageList } from "./MessageList";
import { ChatInput } from "./ChatInput";

interface WidgetWindowProps {
  chatState: ReturnType<typeof import("@/hooks/useChat").useChat>;
  isFullscreen: boolean;
  onMinimize: () => void;
}

/**
 * Chat window container encapsulating header, AI notice banner,
 * message list (kèm typing indicator), and input area.
 * Luôn có trong trang; đóng/mở bằng hiệu ứng mờ dần + thu nhỏ. Khi đóng thì `invisible`
 * nên không bấm hay Tab vào được.
 */
export function WidgetWindow({ chatState, isFullscreen, onMinimize }: WidgetWindowProps) {
  const { workspace, messages, isOpen, isReady, isLoading, sendMessage, requestHumanEscalation } =
    chatState;

  return (
    <section
      aria-label={UI_TEXT.CHAT_WINDOW_LABEL}
      className={cn(
        "pointer-events-auto w-full h-full bg-white dark:bg-zinc-900 flex flex-col overflow-hidden",
        "origin-bottom-right transition-all duration-200 ease-out motion-reduce:transition-none",
        isFullscreen
          ? "rounded-none"
          : "max-w-[400px] max-h-[640px] border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-xl",
        isOpen ? "visible opacity-100 translate-y-0 scale-100" : "invisible opacity-0 translate-y-3 scale-95"
      )}
    >
      <WidgetHeader
        title={workspace.displayName}
        isOnline={true}
        onMinimize={onMinimize}
        onTalkToHuman={requestHumanEscalation}
      />
      <AiNoticeBanner />
      <MessageList messages={messages} isLoading={isLoading} />
      <ChatInput onSend={sendMessage} disabled={isLoading || !isReady} />
    </section>
  );
}
