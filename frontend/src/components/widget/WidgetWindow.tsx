"use client";

import React from "react";
import { UI_TEXT } from "@/config/constants";
import { cn } from "@/utils";
import { WidgetHeader } from "./WidgetHeader";
import { AiNoticeBanner } from "./AiNoticeBanner";
import { MessageList } from "./MessageList";
import { ChatInput } from "./ChatInput";
import { QuickReplies } from "./QuickReplies";
import { SupportTicketModal } from "./SupportTicketModal";

interface WidgetWindowProps {
  chatState: ReturnType<typeof import("@/hooks/useChat").useChat>;
  isFullscreen: boolean;
  onMinimize: () => void;
}

/**
 * Chat window container encapsulating header, AI notice banner,
 * message list (with typing indicator), Telegram-style quick popup menu, and input area.
 * Features a springy open/collapse transition with multi-layer shadow and rounded borders.
 */
export function WidgetWindow({ chatState, isFullscreen, onMinimize }: WidgetWindowProps) {
  const {
    workspace,
    workspaceId,
    sessionId,
    messages,
    isOpen,
    isReady,
    isLoading,
    sendMessage,
    selectQuickMenuItem,
    requestHumanEscalation,
    startNewChat,
    supportModalOpen,
    setSupportModalOpen,
    handleSupportTicketCreated,
  } = chatState;

  return (
    <section
      aria-label={UI_TEXT.CHAT_WINDOW_LABEL}
      className={cn(
        "relative pointer-events-auto w-full h-full bg-white dark:bg-zinc-900 flex flex-col overflow-hidden",
        "origin-bottom-right transition-all duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none",
        isFullscreen
          ? "rounded-none shadow-none"
          : "max-w-[400px] max-h-[640px] rounded-2xl border border-zinc-200/90 dark:border-zinc-800 shadow-[0_20px_60px_-15px_rgba(0,0,0,0.22),0_0_0_1px_rgba(0,0,0,0.06)] dark:shadow-[0_25px_70px_-15px_rgba(0,0,0,0.85),0_0_0_1px_rgba(255,255,255,0.1)]",
        isOpen
          ? "visible opacity-100 translate-y-0 scale-100 pointer-events-auto"
          : "invisible opacity-0 translate-y-6 scale-90 pointer-events-none"
      )}
    >
      <WidgetHeader
        title={workspace.displayName}
        isOnline={true}
        onMinimize={onMinimize}
        onTalkToHuman={requestHumanEscalation}
        onNewChat={startNewChat}
      />
      <AiNoticeBanner />
      <MessageList messages={messages} isLoading={isLoading} />
      <QuickReplies
        replies={workspace.quickReplies || []}
        menuItems={workspace.quickMenu || []}
        onSelect={sendMessage}
        onSelectMenuItem={selectQuickMenuItem}
        onOpenSupportTicket={() => setSupportModalOpen(true)}
        disabled={isLoading || !isReady}
      />
      <ChatInput onSend={sendMessage} disabled={isLoading || !isReady} />

      {/* Support ticket creation modal (W4, BizCare §1.4.3) */}
      <SupportTicketModal
        isOpen={supportModalOpen}
        onClose={() => setSupportModalOpen(false)}
        workspaceId={workspaceId}
        sessionId={sessionId}
        onTicketCreated={handleSupportTicketCreated}
      />
    </section>
  );
}
