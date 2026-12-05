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
 *
 * The panel is a bounded three-zone flex column (identity header, scrollable
 * body, sticky footer) so it never overflows a short viewport.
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
          "flex h-9 cursor-pointer items-center gap-2 rounded-lg border border-edgeHair bg-surface px-2.5 text-xs font-medium text-ink",
          "motion-safe:transition-[background-color,border-color] motion-safe:duration-150 hover:border-edgeStrong hover:bg-surface-subtle",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 focus-visible:ring-offset-2 focus-visible:ring-offset-surface"
        )}
      >
        <Avatar name={user.full_name || user.username} size="sm" />
        <span className="hidden max-w-[9rem] truncate sm:inline">
          {user.full_name || user.username}
        </span>
        <span className="rounded-md border border-edgeHair bg-surface-subtle px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-ink-soft">
          {user.role}
        </span>
        <svg
          aria-hidden="true"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
          className={cn(
            "h-3.5 w-3.5 text-ink-mute motion-safe:transition-transform motion-safe:duration-150",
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
            "absolute right-0 top-full z-50 mt-2 flex max-h-[min(calc(100vh-5rem),34rem)] w-[min(calc(100vw-1.5rem),23rem)] origin-top-right flex-col overflow-hidden rounded-xl border border-edgeStrong/80 bg-surface-elevated text-ink shadow-popover",
            "motion-safe:animate-popover"
          )}
        >
          {/* Zone 1 — identity header */}
          <div className="flex shrink-0 items-center gap-3 border-b border-edgeHair bg-surface-subtle/50 px-4 py-3.5">
            <Avatar name={user.full_name || user.username} size="md" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-[13px] font-semibold text-ink">
                {user.full_name || user.username}
              </p>
              <p className="truncate text-[11.5px] text-ink-soft">{user.email}</p>
            </div>
            <span className="shrink-0 rounded-md border border-edgeHair bg-surface px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-ink-soft">
              {user.role}
            </span>
          </div>

          {/* Zone 2 — scrollable body */}
          <div className="bizcare-scroll min-h-0 flex-1 overflow-y-auto px-4 py-3.5">
            <SessionsPanel onNotify={onNotify} onSessionRevoked={onSessionRevoked} />
          </div>

          {/* Zone 3 — sticky footer */}
          <div className="shrink-0 border-t border-edgeHair bg-surface-subtle/40 px-4 py-3">
            <button
              type="button"
              onClick={() => void handleLogout()}
              disabled={loggingOut}
              className={cn(
                "flex w-full cursor-pointer items-center justify-center gap-2 rounded-lg border border-status-urgent/30 bg-status-urgent/[0.08] px-3 py-2 text-xs font-semibold text-status-urgent",
                "motion-safe:transition-[background-color] motion-safe:duration-150 hover:bg-status-urgent/[0.15]",
                "disabled:cursor-not-allowed disabled:opacity-50",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40 focus-visible:ring-offset-2 focus-visible:ring-offset-surface"
              )}
            >
              <svg
                aria-hidden="true"
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
                strokeWidth={2}
                className="h-3.5 w-3.5"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  d="M15.75 9V5.25A2.25 2.25 0 0013.5 3h-6a2.25 2.25 0 00-2.25 2.25v13.5A2.25 2.25 0 007.5 21h6a2.25 2.25 0 002.25-2.25V15m3 0l3-3m0 0l-3-3m3 3H9"
                />
              </svg>
              {loggingOut ? ACCOUNT_UI_TEXT.LOGGING_OUT : ACCOUNT_UI_TEXT.LOGOUT}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
