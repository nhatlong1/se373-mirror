"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { Headphones, MessageSquareOff, RefreshCw, X } from "lucide-react";
import { HOST_EVENTS, UI_LABELS, UI_TEXT } from "@/config/constants";
import { LiveBanner } from "@/components/ui/LiveBanner";
import { cn } from "@/utils";
import { WidgetLauncher } from "./WidgetLauncher";

export interface WidgetBlockedCardProps {
  /** Plain-language customer heading (never raw HTTP codes or workspace IDs). */
  title?: string;
  /** Plain-language customer explanation. */
  detail?: string;
  /** Structured developer diagnostic emitted once via console.warn on mount, never shown in UI. */
  debugMessage?: string;
  /** Optional override for retry action (defaults to reloading the widget frame). */
  onRetry?: () => void;
}

const FALLBACK_THEME_STYLE = {
  "--widget-accent": "#7E2136",
  "--w-bg": "#FAF8F5",
  "--w-accent-ink": "#7E2136",
} as React.CSSProperties;

function notifyHost(type: string) {
  if (window.parent === window) return;
  window.parent.postMessage({ type }, "*");
}

/**
 * Customer-facing fallback when widget security validation fails.
 * Starts minimized as the corner launcher button (never auto-expands on mount)
 * and opens a calm, dismissible Vietnamese unavailability card only on click.
 */
export function WidgetBlockedCard({
  title = UI_TEXT.BLOCKED_TITLE,
  detail = UI_TEXT.BLOCKED_DETAIL,
  debugMessage,
  onRetry,
}: WidgetBlockedCardProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isRetrying, setIsRetrying] = useState(false);

  const hasWarnedRef = useRef(false);
  const launcherRef = useRef<HTMLButtonElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const prevIsOpenRef = useRef(isOpen);

  // Emit technical diagnostics once to DevTools console on mount for merchant developers.
  useEffect(() => {
    if (!debugMessage || hasWarnedRef.current) return;
    hasWarnedRef.current = true;
    console.warn(debugMessage);
  }, [debugMessage]);

  // Listen for responsive fullscreen layout updates from embed.js.
  useEffect(() => {
    const handleMessage = (event: MessageEvent) => {
      if (window.parent === window || event.source !== window.parent) return;
      const data = event.data as { type?: unknown; fullscreen?: unknown } | null;
      if (data?.type === HOST_EVENTS.LAYOUT) {
        setIsFullscreen(data.fullscreen === true);
      }
    };
    window.addEventListener("message", handleMessage);
    return () => window.removeEventListener("message", handleMessage);
  }, []);

  const handleOpen = useCallback(() => {
    setIsOpen(true);
    notifyHost(HOST_EVENTS.EXPAND);
  }, []);

  const handleClose = useCallback(() => {
    setIsOpen(false);
    notifyHost(HOST_EVENTS.MINIMIZE);
  }, []);

  const handleRetry = useCallback(() => {
    setIsRetrying(true);
    if (onRetry) {
      onRetry();
      return;
    }
    window.location.reload();
  }, [onRetry]);

  // Allow dismissing the open fallback card with Escape.
  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        handleClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, handleClose]);

  // Coordinate focus transitions without stealing focus on initial page load.
  useEffect(() => {
    if (prevIsOpenRef.current === isOpen) return;
    prevIsOpenRef.current = isOpen;

    if (isOpen) {
      closeButtonRef.current?.focus({ preventScroll: true });
    } else {
      launcherRef.current?.focus({ preventScroll: true });
    }
  }, [isOpen]);

  return (
    <main
      className="relative h-screen w-full overflow-hidden bg-transparent"
      style={FALLBACK_THEME_STYLE}
    >
      {isOpen && (
        <div
          className={cn(
            "absolute inset-0 flex items-end justify-end",
            !isFullscreen && "p-4"
          )}
        >
          <aside
            aria-label={UI_TEXT.GENERIC_TITLE}
            className={cn(
              "flex flex-col justify-between overflow-hidden bg-[#FAF8F5] text-[#2D2426]",
              isFullscreen
                ? "h-full w-full rounded-none border-0 shadow-none"
                : "w-full max-w-[360px] min-h-[300px] rounded-2xl border border-[#E8DFD9] shadow-[0_12px_32px_-4px_rgba(45,36,38,0.10),0_4px_12px_-2px_rgba(45,36,38,0.05)]"
            )}
          >
            <div aria-hidden="true" className="h-[3px] w-full shrink-0 bg-[#7E2136]" />

            <header className="flex items-center justify-between border-b border-[#E8DFD9]/70 bg-white/60 px-4 py-3">
              <div className="flex items-center gap-2.5">
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#F4E5E8] text-[#7E2136]">
                  <Headphones className="h-4 w-4" strokeWidth={1.8} aria-hidden="true" />
                </div>
                <h2 className="text-[14px] font-semibold tracking-tight text-[#2D2426]">
                  {UI_TEXT.GENERIC_TITLE}
                </h2>
              </div>

              <button
                ref={closeButtonRef}
                type="button"
                onClick={handleClose}
                aria-label={UI_TEXT.MINIMIZE}
                className="bizcare-widget-focus flex h-7 w-7 cursor-pointer items-center justify-center rounded-full text-[#6E6164] transition-colors hover:bg-[#F4E5E8]/60 hover:text-[#2D2426]"
              >
                <X className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
              </button>
            </header>

            <section className="flex flex-1 flex-col items-center justify-center px-6 py-5 text-center">
              <LiveBanner tone="error" unstyled className="flex flex-col items-center">
                <div className="mb-3.5 flex h-12 w-12 items-center justify-center rounded-full bg-[#F4E5E8] text-[#7E2136]">
                  <MessageSquareOff className="h-6 w-6" strokeWidth={1.75} aria-hidden="true" />
                </div>
                <h1 className="mb-1.5 text-[15px] font-semibold leading-snug text-[#2D2426]">
                  {title}
                </h1>
                <p className="max-w-[280px] text-[13px] leading-relaxed text-[#6E6164]">
                  {detail}
                </p>
              </LiveBanner>
            </section>

            <footer className="flex flex-col items-center gap-2 px-5 pb-4 pt-1">
              <button
                type="button"
                onClick={handleRetry}
                aria-label={UI_TEXT.BLOCKED_RETRY}
                className="bizcare-widget-focus flex h-10 w-full cursor-pointer items-center justify-center gap-2 rounded-full bg-[#7E2136] text-[13.5px] font-medium text-white shadow-sm transition-colors hover:bg-[#68192B]"
              >
                <RefreshCw
                  className={cn(
                    "h-4 w-4 transition-transform duration-500",
                    isRetrying && "animate-spin"
                  )}
                  strokeWidth={2}
                  aria-hidden="true"
                />
                <span>{UI_TEXT.BLOCKED_RETRY}</span>
              </button>

              <button
                type="button"
                onClick={handleClose}
                aria-label={UI_LABELS.CLOSE}
                className="bizcare-widget-focus cursor-pointer rounded px-3 py-1 text-[12.5px] text-[#6E6164] transition-colors hover:text-[#2D2426]"
              >
                {UI_LABELS.CLOSE}
              </button>
            </footer>
          </aside>
        </div>
      )}

      <div
        className={cn(
          "absolute bottom-4 right-4",
          isOpen && "pointer-events-none"
        )}
      >
        <WidgetLauncher onClick={handleOpen} isHidden={isOpen} buttonRef={launcherRef} />
      </div>
    </main>
  );
}