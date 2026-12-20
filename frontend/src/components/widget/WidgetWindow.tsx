"use client";

import React from "react";
import { UI_TEXT } from "@/config/constants";
import { resolveChatTitle } from "@/config/workspaces";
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
    typingStatus,
    sendMessage,
    interruptAnswer,
    selectQuickMenuItem,
    requestHumanEscalation,
    startNewChat,
    supportModalOpen,
    setSupportModalOpen,
    handleSupportTicketCreated,
    queuedMessages,
    removeQueuedMessage,
  } = chatState;

  const assistantDisplayName = resolveChatTitle(workspace);

  return (
    <section
      aria-label={UI_TEXT.CHAT_WINDOW_LABEL}
      className={cn(
        "bizcare-widget relative flex h-full w-full flex-col overflow-hidden bg-[#FBF9F4] text-[#23261F]",
        "origin-bottom-right transition-all duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none",
        isFullscreen
          ? "rounded-none shadow-none"
          : "max-w-[400px] max-h-[640px] rounded-[24px] border border-[#E7E1D5] shadow-[0_6px_14px_-4px_rgba(35,38,31,0.12),0_1px_0_rgba(255,255,255,0.9)_inset]",
        isOpen
          ? "visible opacity-100 translate-y-0 scale-100 pointer-events-auto"
          : "invisible opacity-0 translate-y-6 scale-90 pointer-events-none"
      )}
    >
      <div aria-hidden="true" className="h-[3px] w-full shrink-0 bg-[var(--widget-accent)]" />
      <WidgetHeader
        title={workspace.displayName}
        assistantName={workspace.assistantName}
        subtitle={
          assistantDisplayName !== workspace.displayName ? workspace.displayName : undefined
        }
        isOnline={true}
        onMinimize={onMinimize}
        onTalkToHuman={requestHumanEscalation}
        onNewChat={startNewChat}
      />
      <AiNoticeBanner />
      <MessageList
        messages={messages}
        isLoading={isLoading}
        typingStatus={typingStatus}
        assistantName={assistantDisplayName}
        onConfirmAction={sendMessage}
      />
      <QuickReplies
        menuItems={workspace.quickMenu || []}
        onSelect={sendMessage}
        onSelectMenuItem={selectQuickMenuItem}
        onOpenSupportTicket={() => setSupportModalOpen(true)}
        disabled={!isReady}
      />
      <ChatInput
        onSend={sendMessage}
        disabled={!isReady}
        isLoading={isLoading}
        onInterrupt={interruptAnswer}
        queuedMessages={queuedMessages}
        onRemoveQueued={removeQueuedMessage}
      />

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
