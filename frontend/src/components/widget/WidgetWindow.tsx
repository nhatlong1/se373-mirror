"use client";

import React from "react";
import { Clock } from "lucide-react";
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
  sectionRef?: React.Ref<HTMLElement>;
}

/**
 * Chat window container encapsulating header, AI notice banner,
 * message list (with typing indicator), Telegram-style quick popup menu, and input area.
 * Features a springy open/collapse transition with multi-layer shadow and rounded borders.
 */
export function WidgetWindow({ chatState, isFullscreen, onMinimize, sectionRef }: WidgetWindowProps) {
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
    retryMessage,
    interruptAnswer,
    selectQuickMenuItem,
    requestHumanEscalation,
    startNewChat,
    supportModalOpen,
    setSupportModalOpen,
    handleSupportTicketCreated,
    queuedMessages,
    removeQueuedMessage,
    pendingReviews = [],
  } = chatState;

  const assistantDisplayName = resolveChatTitle(workspace);

  return (
    <section
      ref={sectionRef}
      aria-label={UI_TEXT.CHAT_WINDOW_LABEL}
      aria-hidden={!isOpen || undefined}
      inert={!isOpen || undefined}
      className={cn(
        "relative flex h-full w-full flex-col overflow-hidden bg-[var(--w-bg)] text-[var(--w-ink)]",
        "origin-bottom-right transition-all duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none",
        isFullscreen
          ? "rounded-none shadow-none"
          : "max-w-[400px] max-h-[640px] rounded-[24px] border border-[var(--w-border)] shadow-[var(--w-window-shadow)]",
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
      {pendingReviews.length > 0 && (
        <div
          role="status"
          aria-live="polite"
          className="flex select-none items-center justify-center gap-1.5 border-b border-[var(--w-pending-border)] bg-[var(--w-pending-bg)] px-3 py-1.5 text-center"
        >
          <Clock
            className="h-3.5 w-3.5 shrink-0 text-[var(--w-pending-icon)]"
            strokeWidth={1.8}
            aria-hidden="true"
          />
          <p className="text-[11px] font-medium leading-[1.35] text-[var(--w-pending-ink)]">
            {UI_TEXT.PENDING_REVIEW_BANNER}
          </p>
        </div>
      )}
      <MessageList
        messages={messages}
        isLoading={isLoading}
        typingStatus={typingStatus}
        assistantName={assistantDisplayName}
        onConfirmAction={sendMessage}
        onRetryMessage={retryMessage}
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
        summaryPlaceholder={workspace.summaryPlaceholder}
        onTicketCreated={handleSupportTicketCreated}
      />
    </section>
  );
}
