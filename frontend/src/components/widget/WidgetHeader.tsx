"use client";
import { Minus, RefreshCw, User } from "lucide-react";

import React from "react";
import { UI_TEXT } from "@/config/constants";

interface WidgetHeaderProps {
  title: string;
  /** Tên trợ lý AI cấu hình trên Portal — được ưu tiên hiển thị làm tiêu đề chính */
  assistantName?: string;
  /** Dòng phụ hiển thị tên doanh nghiệp khi tiêu đề chính là tên trợ lý */
  subtitle?: string;
  isOnline: boolean;
  onMinimize: () => void;
  onTalkToHuman: () => void;
  onNewChat?: () => void;
}

function initialsOf(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((word) => word[0])
    .join("")
    .toUpperCase();
}

/**
 * Widget header: a quiet, paper-toned concierge bar with the business monogram,
 * a live status line and the two actions a customer needs (human support, new chat).
 */
export function WidgetHeader({
  title,
  assistantName,
  subtitle,
  isOnline,
  onMinimize,
  onTalkToHuman,
  onNewChat,
}: WidgetHeaderProps) {
  const displayTitle = assistantName?.trim() || title;
  const statusLabel = isOnline ? UI_TEXT.ONLINE_STATUS : UI_TEXT.OFFLINE_STATUS;
  const brandSubtitle =
    subtitle?.trim() && subtitle.trim() !== displayTitle ? subtitle.trim() : null;

  return (
    <div className="flex select-none items-center justify-between gap-2 border-b border-[var(--w-border)] bg-[var(--w-bg)] px-3.5 py-3">
      <div className="flex min-w-0 flex-1 items-center gap-2.5">
        <div className="relative flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[var(--widget-accent-soft)] ring-1 ring-[var(--w-border)]">
          <span className="text-[12px] font-bold tracking-tight text-[var(--w-accent-ink)]">
            {initialsOf(displayTitle)}
          </span>
        </div>

        <div className="min-w-0">
          <h3 className="truncate text-[15px] font-semibold leading-tight tracking-[-0.01em] text-[var(--w-ink)]">
            {displayTitle}
          </h3>
          <p className="mt-0.5 flex items-center gap-1.5 truncate text-[11px] font-medium text-[var(--w-ink-mute)]">
            <span
              className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                isOnline ? "bg-emerald-500" : "bg-stone-400"
              }`}
              aria-hidden="true"
            />
            <span className="truncate">
              {brandSubtitle ? `${statusLabel} · ${brandSubtitle}` : statusLabel}
            </span>
          </p>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-0.5">
        <button
          type="button"
          onClick={onTalkToHuman}
          title={UI_TEXT.TALK_TO_HUMAN_HINT}
          aria-label={UI_TEXT.TALK_TO_HUMAN}
          className="inline-flex cursor-pointer items-center whitespace-nowrap rounded-full border border-[var(--w-border-strong)] bg-[var(--w-surface-pill)] px-2 py-1.5 text-[11px] font-semibold text-[var(--w-ink-soft)] motion-safe:transition-[background-color,border-color,color,box-shadow] motion-safe:duration-200 hover:border-[color:var(--widget-accent)] hover:text-[var(--w-accent-ink)] hover:shadow-[0_4px_12px_-6px_rgba(35,38,31,0.25)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)] focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--w-bg)] min-[360px]:gap-1.5"
        >
          <User className="h-3.5 w-3.5 shrink-0" strokeWidth={1.8} aria-hidden="true" />
          <span className="sr-only min-[360px]:not-sr-only">{UI_TEXT.TALK_TO_HUMAN}</span>
        </button>

        {onNewChat && (
          <button
            type="button"
            onClick={onNewChat}
            title="Bắt đầu cuộc trò chuyện mới"
            aria-label="Cuộc trò chuyện mới"
            className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-full text-[var(--w-ink-mute)] motion-safe:transition-[background-color,color,transform] motion-safe:duration-200 hover:bg-[var(--widget-accent-soft)] hover:text-[var(--w-accent-ink)] motion-safe:hover:scale-[1.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)] focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--w-bg)]"
          >
            <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.9} aria-hidden="true" />
          </button>
        )}

        <button
          type="button"
          onClick={onMinimize}
          aria-label={UI_TEXT.MINIMIZE}
          title={UI_TEXT.MINIMIZE}
          className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-full text-[var(--w-ink-mute)] motion-safe:transition-[background-color,color,transform] motion-safe:duration-200 hover:bg-[var(--widget-accent-soft)] hover:text-[var(--w-accent-ink)] motion-safe:hover:scale-[1.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)] focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--w-bg)]"
        >
          <Minus className="h-4 w-4" strokeWidth={2.2} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}