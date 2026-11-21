"use client";

import React, { useState } from "react";
import { QuickMenuItem } from "@/types";

interface QuickRepliesProps {
  replies: string[];
  menuItems?: QuickMenuItem[];
  onSelect: (reply: string) => void;
  onSelectMenuItem?: (item: QuickMenuItem) => void;
  onOpenSupportTicket: () => void;
  disabled?: boolean;
}

/**
 * Popup menu phân nhánh dạng inline keyboard kiểu Telegram + dải nút gợi ý nhanh.
 * Cho phép khách chọn đáp án fix cứng đã kiểm chứng (không phải qua regex phân tích ý định)
 * hoặc mở form Gặp nhân viên tạo ticket (W4).
 *
 * STRICT CONSTRAINT: No regular expressions are used in this component.
 */
export function QuickReplies({
  replies,
  menuItems = [],
  onSelect,
  onSelectMenuItem,
  onOpenSupportTicket,
  disabled = false,
}: QuickRepliesProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [navStack, setNavStack] = useState<QuickMenuItem[]>([]);

  const hasReplies = replies && replies.length > 0;
  const hasMenu = menuItems && menuItems.length > 0;
  if (!hasReplies && !hasMenu) return null;

  const currentParent = navStack.length > 0 ? navStack[navStack.length - 1] : null;
  const currentItems = currentParent?.children ?? menuItems;

  const handleQuickPillClick = (itemText: string) => {
    if (disabled) return;
    const lower = itemText.toLowerCase();
    if (lower.includes("gặp nhân viên") || lower.includes("hỗ trợ")) {
      onOpenSupportTicket();
      return;
    }
    // Nếu khớp một nhánh có câu trả lời fix cứng ở menu chính, dùng luôn nhánh đó
    for (const m of menuItems) {
      if (m.label === itemText || (m.children && itemText.includes("Chính sách"))) {
        if (m.children && m.children.length > 0) {
          setNavStack([m]);
          setMenuOpen(true);
          return;
        }
        if (m.answer && onSelectMenuItem) {
          onSelectMenuItem(m);
          return;
        }
      }
    }
    onSelect(itemText);
  };

  const handleMenuItemClick = (item: QuickMenuItem) => {
    if (disabled) return;
    if (item.children && item.children.length > 0) {
      setNavStack((prev) => [...prev, item]);
      return;
    }
    setMenuOpen(false);
    setNavStack([]);
    if (item.action === "open_support_ticket") {
      onOpenSupportTicket();
      return;
    }
    if (onSelectMenuItem) {
      onSelectMenuItem(item);
    } else if (item.agentPrompt) {
      onSelect(item.agentPrompt);
    } else {
      onSelect(item.label);
    }
  };

  return (
    <div className="relative select-none">
      {/* Telegram-style Bot Popup Menu Panel */}
      {menuOpen && hasMenu && (
        <div
          role="dialog"
          aria-label="Menu chọn nhanh thông tin"
          className="absolute bottom-full left-2 right-2 mb-1.5 z-30 rounded-2xl bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-700 shadow-2xl overflow-hidden"
        >
          <div className="flex items-center justify-between px-3 py-2 bg-zinc-50 dark:bg-zinc-800/80 border-b border-zinc-200 dark:border-zinc-800">
            <div className="flex items-center gap-1.5 min-w-0">
              {navStack.length > 0 && (
                <button
                  type="button"
                  onClick={() => setNavStack((prev) => prev.slice(0, -1))}
                  className="text-xs px-1.5 py-0.5 rounded-md bg-zinc-200/80 dark:bg-zinc-700 text-zinc-700 dark:text-zinc-200 hover:bg-zinc-300 dark:hover:bg-zinc-600 transition-colors"
                >
                  ← Quay lại
                </button>
              )}
              <span className="text-xs font-bold text-zinc-800 dark:text-zinc-100 truncate">
                {currentParent ? currentParent.label : "☰ Menu chọn nhanh (Đáp án chuẩn)"}
              </span>
            </div>
            <button
              type="button"
              onClick={() => {
                setMenuOpen(false);
                setNavStack([]);
              }}
              aria-label="Đóng menu"
              className="text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200 text-xs font-bold px-1.5 py-0.5"
            >
              ✕
            </button>
          </div>

          <div className="max-h-56 overflow-y-auto p-2 space-y-1.5">
            {currentItems.map((item) => (
              <button
                key={item.id}
                type="button"
                disabled={disabled}
                onClick={() => handleMenuItemClick(item)}
                className="w-full text-left px-3 py-2 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50/70 dark:bg-zinc-800/40 hover:bg-blue-50 dark:hover:bg-blue-950/40 hover:border-blue-400 transition-all flex items-center justify-between gap-2 disabled:opacity-50"
              >
                <div className="min-w-0">
                  <div className="text-xs font-semibold text-zinc-800 dark:text-zinc-100 truncate">
                    {item.label}
                  </div>
                  {item.description && (
                    <div className="text-[11px] text-zinc-500 dark:text-zinc-400 truncate">
                      {item.description}
                    </div>
                  )}
                </div>
                <span className="text-xs text-zinc-400 shrink-0">
                  {item.children && item.children.length > 0 ? "›" : "↵"}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Horizontal quick bar + Telegram-style Menu trigger */}
      <div className="px-3 py-2 border-t border-zinc-100 dark:border-zinc-800/80 bg-zinc-50/70 dark:bg-zinc-900/60 flex items-center gap-1.5 overflow-x-auto no-scrollbar">
        {hasMenu && (
          <button
            type="button"
            disabled={disabled}
            onClick={() => {
              setMenuOpen((prev) => !prev);
              setNavStack([]);
            }}
            aria-expanded={menuOpen}
            className={`whitespace-nowrap shrink-0 text-xs px-2.5 py-1 rounded-full font-semibold transition-all duration-200 border shadow-xs active:scale-95 disabled:opacity-50 ${
              menuOpen
                ? "bg-blue-600 text-white border-blue-600"
                : "bg-indigo-600 text-white border-indigo-600 hover:bg-indigo-700"
            }`}
          >
            ☰ Menu
          </button>
        )}

        {replies.map((reply) => {
          const lower = reply.toLowerCase();
          const isSupport = lower.includes("gặp nhân viên") || lower.includes("hỗ trợ");
          return (
            <button
              key={reply}
              type="button"
              disabled={disabled}
              onClick={() => handleQuickPillClick(reply)}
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
    </div>
  );
}
