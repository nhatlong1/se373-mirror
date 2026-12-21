"use client";
import { ChevronDown, Menu, X } from "lucide-react";

import React, { useState } from "react";
import { QuickMenuItem } from "@/types";

interface QuickRepliesProps {
  menuItems?: QuickMenuItem[];
  onSelect: (reply: string) => void;
  onSelectMenuItem?: (item: QuickMenuItem) => void;
  onOpenSupportTicket: () => void;
  disabled?: boolean;
}

/**
 * Một lối vào duy nhất cho các câu trả lời đã kiểm chứng: nút Menu.
 * Menu phân nhánh kiểu Telegram giúp khách tìm nhanh chính sách/liên hệ mà
 * không biến khung chat thành một hàng nút ngang dài.
 *
 * STRICT CONSTRAINT: No regular expressions are used in this component.
 */
export function QuickReplies({
  menuItems = [],
  onSelect,
  onSelectMenuItem,
  onOpenSupportTicket,
  disabled = false,
}: QuickRepliesProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [navStack, setNavStack] = useState<QuickMenuItem[]>([]);

  const hasMenu = menuItems.length > 0;
  if (!hasMenu) return null;

  const currentParent = navStack.length > 0 ? navStack[navStack.length - 1] : null;
  const currentItems = currentParent?.children ?? menuItems;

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
      {menuOpen && (
        <div
          role="menu"
          aria-label="Menu câu hỏi nhanh"
          className="absolute bottom-full left-3 right-3 z-30 mb-2 overflow-hidden rounded-2xl border border-[var(--w-border)] bg-[var(--w-surface-elevated)] shadow-[var(--w-menu-shadow)]"
        >
          <div className="flex items-center justify-between gap-2 border-b border-[var(--w-border-subtle)] px-4 py-2.5">
            <div className="flex min-w-0 items-center gap-2">
              {navStack.length > 0 && (
                <button
                  type="button"
                  onClick={() => setNavStack((prev) => prev.slice(0, -1))}
                  className="rounded-full border border-[var(--w-border-input)] px-2 py-0.5 text-[10px] font-semibold text-[var(--w-ink-mute)] motion-safe:transition-colors hover:border-[color:var(--widget-accent)] hover:text-[var(--w-accent-ink)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)]"
                >
                  ← Quay lại
                </button>
              )}
              <span className="truncate text-[12px] font-semibold text-[var(--w-ink-heading)]">
                {currentParent ? currentParent.label : "Menu câu hỏi nhanh"}
              </span>
            </div>
            <button
              type="button"
              onClick={() => {
                setMenuOpen(false);
                setNavStack([]);
              }}
              aria-label="Đóng menu"
              className="flex h-6 w-6 items-center justify-center rounded-full text-[var(--w-ink-mute)] motion-safe:transition-colors hover:bg-[var(--widget-accent-soft)] hover:text-[var(--w-accent-ink)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)]"
            >
              <X className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
            </button>
          </div>

          <div className="max-h-60 overflow-y-auto">
            {currentItems.map((item) => (
              <button
                key={item.id}
                type="button"
                role="menuitem"
                disabled={disabled}
                onClick={() => handleMenuItemClick(item)}
                className="flex w-full items-center justify-between gap-3 border-b border-[var(--w-border-menu-item)] px-4 py-2.5 text-left last:border-b-0 motion-safe:transition-colors hover:bg-[var(--widget-accent-soft)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[color:var(--widget-accent)] disabled:cursor-not-allowed disabled:opacity-50"
              >
                <span className="min-w-0">
                  <span className="block truncate text-[12.5px] font-semibold text-[var(--w-ink-item)]">
                    {item.label}
                  </span>
                  {item.description && (
                    <span className="mt-0.5 block truncate text-[10.5px] text-[var(--w-ink-mute)]">
                      {item.description}
                    </span>
                  )}
                </span>
                <span className="shrink-0 text-[13px] text-[var(--w-ink-chevron)]">
                  {item.children && item.children.length > 0 ? "›" : "↵"}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="flex items-center bg-[var(--w-bg)] px-4 pb-1 pt-2">
        <button
          type="button"
          disabled={disabled}
          onClick={() => {
            setMenuOpen((prev) => !prev);
            setNavStack([]);
          }}
          aria-expanded={menuOpen}
          aria-haspopup="menu"
          className={`inline-flex cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-full border px-3 py-1.5 text-[11px] font-semibold motion-safe:transition-[background-color,border-color,color,box-shadow] motion-safe:duration-200 disabled:cursor-not-allowed disabled:opacity-50 ${
            menuOpen
              ? "border-[color:var(--widget-accent)] bg-[var(--widget-accent-soft)] text-[var(--w-accent-ink)]"
              : "border-[var(--w-border-input)] bg-[var(--w-surface-pill)] text-[var(--w-ink-soft)] hover:border-[color:var(--widget-accent)] hover:text-[var(--w-accent-ink)] hover:shadow-[0_4px_12px_-6px_rgba(35,38,31,0.25)]"
          }`}
        >
          <Menu className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
          Menu
          <ChevronDown className={`h-3 w-3 text-[var(--w-ink-mute)] motion-safe:transition-transform ${
              menuOpen ? "rotate-180" : ""
            }`} strokeWidth={2} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}