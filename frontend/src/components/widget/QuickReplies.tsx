"use client";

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
          className="absolute bottom-full left-3 right-3 z-30 mb-2 overflow-hidden rounded-2xl border border-[#E7E1D5] bg-[#FFFDF9] shadow-[0_20px_55px_-22px_rgba(35,38,31,0.5)]"
        >
          <div className="flex items-center justify-between gap-2 border-b border-[#EFEAE0] px-4 py-2.5">
            <div className="flex min-w-0 items-center gap-2">
              {navStack.length > 0 && (
                <button
                  type="button"
                  onClick={() => setNavStack((prev) => prev.slice(0, -1))}
                  className="rounded-full border border-[#E1DBCF] px-2 py-0.5 text-[10px] font-semibold text-[#6F695F] motion-safe:transition-colors hover:border-[color:var(--widget-accent)] hover:text-[var(--widget-accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)]"
                >
                  ← Quay lại
                </button>
              )}
              <span className="truncate text-[12px] font-semibold text-[#3B3E37]">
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
              className="flex h-6 w-6 items-center justify-center rounded-full text-[#6F695F] motion-safe:transition-colors hover:bg-[var(--widget-accent-soft)] hover:text-[var(--widget-accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)]"
            >
              <svg
                className="h-3.5 w-3.5"
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
                strokeWidth={2}
                aria-hidden="true"
              >
                <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
              </svg>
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
                className="flex w-full items-center justify-between gap-3 border-b border-[#F1ECE3] px-4 py-2.5 text-left last:border-b-0 motion-safe:transition-colors hover:bg-[var(--widget-accent-soft)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[color:var(--widget-accent)] disabled:cursor-not-allowed disabled:opacity-50"
              >
                <span className="min-w-0">
                  <span className="block truncate text-[12.5px] font-semibold text-[#353831]">
                    {item.label}
                  </span>
                  {item.description && (
                    <span className="mt-0.5 block truncate text-[10.5px] text-[#6F695F]">
                      {item.description}
                    </span>
                  )}
                </span>
                <span className="shrink-0 text-[13px] text-[#B0A99D]">
                  {item.children && item.children.length > 0 ? "›" : "↵"}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="flex items-center bg-[#FBF9F4] px-4 pb-1 pt-2">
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
              ? "border-[color:var(--widget-accent)] bg-[var(--widget-accent-soft)] text-[var(--widget-accent)]"
              : "border-[#E1DBCF] bg-white/70 text-[#5D5A52] hover:border-[color:var(--widget-accent)] hover:text-[var(--widget-accent)] hover:shadow-[0_4px_12px_-6px_rgba(35,38,31,0.25)]"
          }`}
        >
          <svg
            className="h-3.5 w-3.5"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={1.8}
            aria-hidden="true"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M4 6h16M4 12h16M4 18h16"
            />
          </svg>
          Menu
          <svg
            className={`h-3 w-3 text-[#6F695F] motion-safe:transition-transform ${
              menuOpen ? "rotate-180" : ""
            }`}
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={2}
            aria-hidden="true"
          >
            <path strokeLinecap="round" strokeLinejoin="round" d="M6 9l6 6 6-6" />
          </svg>
        </button>
      </div>
    </div>
  );
}