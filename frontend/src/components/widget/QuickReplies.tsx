"use client";

import React from "react";

interface QuickRepliesProps {
  replies: string[];
  onSelect: (reply: string) => void;
  onOpenSupportTicket: () => void;
  disabled?: boolean;
}

/**
 * Quick action buttons / suggestion pills (giống inline keyboard Telegram).
 * Cho phép khách hàng chọn nhanh câu hỏi hoặc mở form hỗ trợ,
 * loại bỏ việc phụ thuộc vào regex phân tích ý định từ người dùng.
 */
export function QuickReplies({
  replies,
  onSelect,
  onOpenSupportTicket,
  disabled = false,
}: QuickRepliesProps) {
  if (!replies || replies.length === 0) return null;

  const handleClick = (item: string) => {
    if (disabled) return;
    if (item.includes("Gặp nhân viên") || item.includes("hỗ trợ")) {
      onOpenSupportTicket();
    } else {
      onSelect(item);
    }
  };

  return (
    <div className="px-3 py-2 border-t border-zinc-100 dark:border-zinc-800/80 bg-zinc-50/70 dark:bg-zinc-900/60 flex items-center gap-1.5 overflow-x-auto no-scrollbar select-none">
      <span className="text-[10px] font-semibold text-zinc-400 shrink-0 uppercase tracking-wider pl-1">
        Gợi ý:
      </span>
      {replies.map((reply) => {
        const isSupport = reply.includes("Gặp nhân viên") || reply.includes("hỗ trợ");
        return (
          <button
            key={reply}
            type="button"
            disabled={disabled}
            onClick={() => handleClick(reply)}
            className={`whitespace-nowrap shrink-0 text-xs px-2.5 py-1 rounded-full font-medium transition-all duration-200 border shadow-xs active:scale-95 disabled:opacity-50 ${
              isSupport
                ? "bg-amber-500/10 text-amber-700 dark:text-amber-400 border-amber-500/30 hover:bg-amber-500/20"
                : "bg-white dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300 border-zinc-200 dark:border-zinc-700 hover:border-blue-500 hover:text-blue-600 dark:hover:text-blue-400 hover:bg-blue-50/50 dark:hover:bg-blue-950/20"
            }`}
          >
            {reply}
          </button>
        );
      })}
    </div>
  );
}
