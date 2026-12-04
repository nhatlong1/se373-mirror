"use client";

import React, { useEffect, useId, useRef, useState } from "react";
import { ACCOUNT_UI_TEXT } from "@/config/constants";
import { User } from "@/types/auth";
import { Avatar } from "@/components/ui/Avatar";
import { SessionsPanel } from "@/components/auth/SessionsPanel";
import { cn } from "@/utils";

interface AccountPopoverProps {
  user: User;
  onLogout: () => void | Promise<void>;
  onNotify?: (tone: "success" | "error", message: string) => void;
  onSessionRevoked?: () => void;
  className?: string;
}

/**
 * Keyboard-operable account menu: Enter/Space opens the trigger, Escape and
 * click-outside close it. Hosts the session list and the async logout action.
 */
export function AccountPopover({
  user,
  onLogout,
  onNotify,
  onSessionRevoked,
  className,
}: AccountPopoverProps) {
  const [open, setOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return;

    const handlePointerDown = (event: MouseEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };

    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await onLogout();
    } finally {
      setLoggingOut(false);
    }
  };

  return (
    <div ref={containerRef} className={cn("relative", className)}>
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-label={ACCOUNT_UI_TEXT.OPEN_MENU}
        onClick={() => setOpen((prev) => !prev)}
        className={cn(
          "flex cursor-pointer items-center gap-2 rounded-xl border border-slate-900/[0.08] bg-white/70 px-2.5 py-1.5 text-xs font-medium text-slate-700 shadow-glass backdrop-blur-md",
          "motion-safe:transition-[background-color,border-color,box-shadow] motion-safe:duration-150 hover:bg-white/90 dark:border-white/[0.08] dark:bg-ink-900/70 dark:text-slate-200 dark:hover:bg-ink-850/90",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2"
        )}
      >
        <Avatar name={user.full_name || user.username} className="h-6 w-6 text-[10px]" />
        <span className="hidden max-w-[9rem] truncate sm:inline">
          {user.full_name || user.username}
        </span>
        <span className="rounded bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-bold uppercase text-indigo-700 dark:text-indigo-300">
          {user.role}
        </span>
        <svg
          aria-hidden="true"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
          className={cn(
            "h-3.5 w-3.5 text-slate-500 motion-safe:transition-transform motion-safe:duration-150 dark:text-slate-400",
            open && "rotate-180"
          )}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 8.25l-7.5 7.5-7.5-7.5" />
        </svg>
      </button>

      {open && (
        <div
          id={panelId}
          role="dialog"
          aria-label={ACCOUNT_UI_TEXT.MENU_LABEL}
          className={cn(
            "absolute right-0 top-full z-50 mt-2 w-[min(92vw,22rem)] origin-top-right rounded-2xl border border-slate-900/[0.08] bg-white/90 p-4 text-slate-900 shadow-glass backdrop-blur-xl",
            "motion-safe:animate-popover dark:border-white/[0.08] dark:bg-ink-900/95 dark:text-slate-100"
          )}
        >
          <div className="mb-3 flex items-center gap-2.5 border-b border-slate-900/[0.06] pb-3 dark:border-white/[0.06]">
            <Avatar name={user.full_name || user.username} />
            <div className="min-w-0">
              <p className="truncate text-xs font-semibold">
                {user.full_name || user.username}
              </p>
              <p className="truncate text-[11px] text-slate-600 dark:text-slate-400">
                {user.email}
              </p>
            </div>
          </div>

          <SessionsPanel onNotify={onNotify} onSessionRevoked={onSessionRevoked} />

          <button
            type="button"
            onClick={() => void handleLogout()}
            disabled={loggingOut}
            className={cn(
              "mt-3 w-full cursor-pointer rounded-xl border border-rose-500/25 bg-rose-500/10 px-3 py-2 text-xs font-semibold text-rose-600",
              "motion-safe:transition-[background-color,box-shadow] motion-safe:duration-150 hover:bg-rose-500/20",
              "disabled:cursor-not-allowed disabled:opacity-50 dark:text-rose-400",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2"
            )}
          >
            {loggingOut ? ACCOUNT_UI_TEXT.LOGGING_OUT : ACCOUNT_UI_TEXT.LOGOUT}
          </button>
        </div>
      )}
    </div>
  );
}
