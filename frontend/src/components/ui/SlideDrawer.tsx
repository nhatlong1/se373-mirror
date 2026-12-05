"use client";

import React, { useEffect, useRef, useState } from "react";
import { cn } from "@/utils";

export interface SlideDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  ariaLabel?: string;
  /** Default: "max-w-2xl" */
  maxWidthClassName?: string;
  headerExtra?: React.ReactNode;
  footer?: React.ReactNode;
  bodyClassName?: string;
  children: React.ReactNode;
}

/** Slide transition + backdrop fade, mirrored on exit so both directions feel the same. */
const DURATION_MS = 240;
/** Mirror on exit so unmounting never cuts the in-flight transition. */
const EXIT_UNMOUNT_MS = 250;

/**
 * Reusable right-to-left slide-over drawer.
 *
 * - Mounts on open, then flips `entered` after a double rAF so the browser
 *   paints the off-screen frame first and the panel actually transitions in.
 * - On close it slides out and only unmounts after the transition completes,
 *   so there is never a hard flash.
 * - Closes on the backdrop, the close button and `Escape`; a text-selection
 *   drag that starts inside the panel and ends on the backdrop does not close.
 * - Opaque `bg-surface` panel: no backdrop blur anywhere.
 */
export function SlideDrawer({
  isOpen,
  onClose,
  title,
  subtitle,
  ariaLabel,
  maxWidthClassName = "max-w-2xl",
  headerExtra,
  footer,
  bodyClassName,
  children,
}: SlideDrawerProps) {
  const [mounted, setMounted] = useState(isOpen);
  const [entered, setEntered] = useState(false);
  const startedInsidePanelRef = useRef(false);

  // Mount / enter / exit state machine.
  useEffect(() => {
    if (isOpen) {
      setMounted(true);
      let raf1 = 0;
      let raf2 = 0;
      raf1 = requestAnimationFrame(() => {
        raf2 = requestAnimationFrame(() => setEntered(true));
      });
      return () => {
        cancelAnimationFrame(raf1);
        cancelAnimationFrame(raf2);
      };
    }

    setEntered(false);
    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const timer = setTimeout(
      () => setMounted(false),
      reduced ? 0 : EXIT_UNMOUNT_MS
    );
    return () => clearTimeout(timer);
  }, [isOpen]);

  // Escape closes the drawer.
  useEffect(() => {
    if (!isOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, onClose]);

  // Lock body scroll while the drawer is on screen.
  useEffect(() => {
    if (!mounted) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previous;
    };
  }, [mounted]);

  if (!mounted) return null;

  const closeButton = (
    <button
      type="button"
      onClick={onClose}
      aria-label="Đóng"
      className="cursor-pointer rounded-lg p-1.5 text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
    >
      <svg aria-hidden="true" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} className="h-4 w-4">
        <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
      </svg>
    </button>
  );

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={ariaLabel ?? (typeof title === "string" ? title : "Chi tiết")}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) startedInsidePanelRef.current = false;
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget && !startedInsidePanelRef.current) {
          onClose();
        }
        startedInsidePanelRef.current = false;
      }}
      className={cn(
        "fixed inset-0 z-50 flex justify-end bg-black/60",
        "transition-opacity duration-[240ms] ease-out motion-reduce:transition-none",
        entered ? "opacity-100" : "pointer-events-none opacity-0"
      )}
    >
      <div
        onMouseDown={() => {
          startedInsidePanelRef.current = true;
        }}
        className={cn(
          "relative flex h-full w-full flex-col border-l border-edgeStrong/80 bg-surface text-ink shadow-2xl",
          "transition-transform duration-[240ms] ease-out motion-reduce:transition-none",
          maxWidthClassName,
          entered ? "translate-x-0" : "translate-x-full"
        )}
      >
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-edgeHair bg-surface px-5 py-4">
          <div className="min-w-0 flex-1">
            <h3 className="truncate text-[15px] font-semibold tracking-tight text-ink">{title}</h3>
            {subtitle && <div className="mt-0.5 truncate text-xs text-ink-soft">{subtitle}</div>}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {headerExtra}
            {closeButton}
          </div>
        </div>

        <div className={cn("bizcare-scroll min-h-0 flex-1 overflow-y-auto bg-surface p-5", bodyClassName)}>
          {children}
        </div>

        {footer && (
          <div className="shrink-0 border-t border-edgeHair bg-surface px-5 py-3.5">{footer}</div>
        )}
      </div>
    </div>
  );
}

export { DURATION_MS as SLIDE_DRAWER_DURATION_MS };
