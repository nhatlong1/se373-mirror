"use client";
import { ChevronDown, Menu, X } from "lucide-react";

import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { MIN_TARGET_SIZE_CLASSES } from "@/components/ui/Button";
import { QuickMenuItem } from "@/types";
import { cn } from "@/utils";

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
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const panelId = useId();
  const headingId = useId();

  const currentParent = navStack.length > 0 ? navStack[navStack.length - 1] : null;
  const currentItems = currentParent?.children ?? menuItems;

  const closeMenu = useCallback((returnFocus = false) => {
    setMenuOpen(false);
    setNavStack([]);
    if (returnFocus) {
      triggerRef.current?.focus();
    }
  }, []);

  useEffect(() => {
    if (!menuOpen) return;
    const handleDocumentKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeMenu(true);
      }
    };
    document.addEventListener("keydown", handleDocumentKeyDown);
    return () => document.removeEventListener("keydown", handleDocumentKeyDown);
  }, [menuOpen, closeMenu]);

  useEffect(() => {
    if (!menuOpen || disabled) return;
    itemRefs.current = itemRefs.current.slice(0, currentItems.length);
    itemRefs.current[0]?.focus();
  }, [menuOpen, navStack.length, currentItems.length, disabled]);

  const hasMenu = menuItems.length > 0;
  if (!hasMenu) return null;

  const handleMenuItemClick = (item: QuickMenuItem) => {
    if (disabled) return;
    if (item.children && item.children.length > 0) {
      setNavStack((prev) => [...prev, item]);
      return;
    }
    closeMenu(true);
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

  const handlePanelKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      closeMenu(true);
      return;
    }

    if (currentItems.length === 0) return;

    const buttons = itemRefs.current.slice(0, currentItems.length);
    const currentIndex = buttons.findIndex((btn) => btn === document.activeElement);

    if (event.key === "ArrowDown") {
      event.preventDefault();
      const nextIndex = currentIndex === -1 ? 0 : (currentIndex + 1) % buttons.length;
      buttons[nextIndex]?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      const nextIndex =
        currentIndex === -1
          ? buttons.length - 1
          : (currentIndex - 1 + buttons.length) % buttons.length;
      buttons[nextIndex]?.focus();
    } else if (event.key === "Home") {
      event.preventDefault();
      buttons[0]?.focus();
    } else if (event.key === "End") {
      event.preventDefault();
      buttons[buttons.length - 1]?.focus();
    }
  };

  return (
    <div className="relative select-none">
      {menuOpen && (
        <div
          id={panelId}
          role="region"
          aria-labelledby={headingId}
          onKeyDown={handlePanelKeyDown}
          className="absolute bottom-full left-3 right-3 z-30 mb-2 overflow-hidden rounded-2xl border border-[var(--w-border)] bg-[var(--w-surface-elevated)] shadow-[var(--w-menu-shadow)]"
        >
          <div className="flex items-center justify-between gap-2 border-b border-[var(--w-border-subtle)] px-4 py-2.5">
            <div className="flex min-w-0 items-center gap-2">
              {navStack.length > 0 && (
                <button
                  type="button"
                  onClick={() => setNavStack((prev) => prev.slice(0, -1))}
                  className={cn(
                    "inline-flex shrink-0 cursor-pointer items-center justify-center rounded-full border border-[var(--w-border-input)] px-2.5 py-1 text-[10px] font-semibold text-[var(--w-ink-mute)] motion-safe:transition-colors hover:border-[color:var(--widget-accent)] hover:text-[var(--w-accent-ink)] bizcare-widget-focus",
                    MIN_TARGET_SIZE_CLASSES
                  )}
                >
                  ← Quay lại
                </button>
              )}
              <span
                id={headingId}
                className="truncate text-[12px] font-semibold text-[var(--w-ink-heading)]"
              >
                {currentParent ? currentParent.label : "Menu câu hỏi nhanh"}
              </span>
            </div>
            <button
              type="button"
              onClick={() => closeMenu(true)}
              aria-label="Đóng menu"
              className="flex h-6 w-6 items-center justify-center rounded-full text-[var(--w-ink-mute)] motion-safe:transition-colors hover:bg-[var(--widget-accent-soft)] hover:text-[var(--w-accent-ink)] bizcare-widget-focus"
            >
              <X className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
            </button>
          </div>

          <ul className="max-h-60 overflow-y-auto">
            {currentItems.map((item, index) => (
              <li
                key={item.id}
                className="border-b border-[var(--w-border-menu-item)] last:border-b-0"
              >
                <button
                  ref={(node) => {
                    itemRefs.current[index] = node;
                  }}
                  type="button"
                  disabled={disabled}
                  onClick={() => handleMenuItemClick(item)}
                  className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left motion-safe:transition-colors hover:bg-[var(--widget-accent-soft)] bizcare-widget-focus-inset disabled:cursor-not-allowed disabled:opacity-50"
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
                  <span aria-hidden="true" className="shrink-0 text-[13px] text-[var(--w-ink-chevron)]">
                    {item.children && item.children.length > 0 ? "›" : "↵"}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="flex items-center bg-[var(--w-bg)] px-4 pb-1 pt-2">
        <button
          ref={triggerRef}
          type="button"
          disabled={disabled}
          onClick={() => {
            setMenuOpen((prev) => !prev);
            setNavStack([]);
          }}
          aria-expanded={menuOpen}
          aria-controls={panelId}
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