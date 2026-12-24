"use client";
import { MessageCircle } from "lucide-react";

import React from "react";
import { UI_TEXT } from "@/config/constants";
import { cn } from "@/utils";

interface WidgetLauncherProps {
  onClick: () => void;
  /** Ẩn đi khi khung chat đang mở */
  isHidden?: boolean;
  buttonRef?: React.Ref<HTMLButtonElement>;
  /** Số phản hồi mới nhận được khi khung chat đang thu gọn */
  unreadCount?: number;
  /** Có phản hồi đang chờ nhân viên duyệt */
  hasPendingReviews?: boolean;
}

/**
 * Floating launcher: a solid tenant-accent disc with a small online marker,
 * an amber waiting dot when staff review is pending, or a numeric badge for unread replies.
 * The label uses the native `title` tooltip because any HTML tooltip above the
 * disc would be clipped by the collapsed iframe boundary.
 */
export function WidgetLauncher({
  onClick,
  isHidden = false,
  buttonRef,
  unreadCount = 0,
  hasPendingReviews = false,
}: WidgetLauncherProps) {
  const safeUnread = Math.max(0, Math.floor(unreadCount));
  const accessibleLabel =
    safeUnread > 0
      ? `${UI_TEXT.OPEN_CHAT} (${safeUnread} ${UI_TEXT.UNREAD_MESSAGES_SUFFIX})`
      : hasPendingReviews
        ? `${UI_TEXT.OPEN_CHAT} (${UI_TEXT.PENDING_REVIEW_LAUNCHER_STATUS})`
        : UI_TEXT.OPEN_CHAT;

  return (
    <div
      className={cn("relative", isHidden && "pointer-events-none")}
      aria-hidden={isHidden || undefined}
      inert={isHidden || undefined}
    >
      <button
        ref={buttonRef}
        type="button"
        onClick={onClick}
        aria-label={accessibleLabel}
        title={accessibleLabel}
        className={cn(
          "relative flex h-14 w-14 cursor-pointer items-center justify-center rounded-full",
          "bg-[var(--widget-accent)] text-white",
          "border border-white/60 shadow-[0_18px_40px_-12px_var(--widget-accent)]",
          "motion-safe:transition-[transform,box-shadow,opacity] motion-safe:duration-300 motion-safe:ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none",
          "hover:scale-[1.04] hover:shadow-[0_22px_48px_-12px_var(--widget-accent)] active:scale-95",
          "bizcare-widget-focus",
          isHidden
            ? "invisible scale-75 rotate-45 opacity-0 pointer-events-none"
            : "visible scale-100 rotate-0 opacity-100 pointer-events-auto"
        )}
      >
        <MessageCircle className="h-6 w-6 text-white" strokeWidth={1.8} aria-hidden="true" />

        {safeUnread > 0 ? (
          <span
            data-testid="launcher-unread-badge"
            className="absolute -right-0.5 -top-0.5 flex h-5 min-w-[20px] items-center justify-center rounded-full border-2 border-[var(--w-bg)] bg-rose-600 px-1 text-[11px] font-bold leading-none tabular-nums text-white shadow-sm"
            aria-hidden="true"
          >
            {safeUnread > 99 ? "99+" : safeUnread}
          </span>
        ) : hasPendingReviews ? (
          <span
            data-testid="launcher-pending-indicator"
            className="absolute right-0.5 top-0.5 h-3.5 w-3.5 rounded-full border-2 border-[var(--w-bg)] bg-amber-400 shadow-sm motion-safe:animate-pulse"
            aria-hidden="true"
          />
        ) : (
          <span
            data-testid="launcher-online-indicator"
            className="absolute right-0.5 top-0.5 h-3.5 w-3.5 rounded-full border-2 border-[var(--w-bg)] bg-emerald-400 shadow-sm"
            aria-hidden="true"
          />
        )}
      </button>
    </div>
  );
}