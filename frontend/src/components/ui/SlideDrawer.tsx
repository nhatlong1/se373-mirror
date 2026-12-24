"use client";
import { X } from "lucide-react";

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
/** Selector matching keyboard-focusable elements inside the drawer. */
const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "textarea:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(", ");

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter((el) => {
    if (el.getAttribute("aria-hidden") === "true" || el.hasAttribute("inert")) {
      return false;
    }
    const style = window.getComputedStyle(el);
    return style.display !== "none" && style.visibility !== "hidden";
  });
}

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
  const panelRef = useRef<HTMLDivElement | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const wasOpenRef = useRef(false);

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

  // Capture the trigger element on open and restore focus to it on close.
  useEffect(() => {
    if (isOpen && !wasOpenRef.current) {
      previousFocusRef.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
      wasOpenRef.current = true;
    } else if (!isOpen && wasOpenRef.current) {
      wasOpenRef.current = false;
      const target = previousFocusRef.current;
      previousFocusRef.current = null;
      if (target?.isConnected) {
        target.focus();
      }
    }
  }, [isOpen]);

  // Restore focus if the drawer unmounts while open.
  useEffect(() => {
    return () => {
      if (wasOpenRef.current) {
        wasOpenRef.current = false;
        const target = previousFocusRef.current;
        previousFocusRef.current = null;
        if (target?.isConnected) {
          target.focus();
        }
      }
    };
  }, []);

  // Move keyboard focus inside the drawer once mounted and open.
  useEffect(() => {
    if (!isOpen || !mounted) return;
    const panel = panelRef.current;
    if (!panel) return;
    if (!panel.contains(document.activeElement)) {
      (closeButtonRef.current ?? panel).focus();
    }
  }, [isOpen, mounted]);

  // Escape closes the drawer; Tab / Shift+Tab stays trapped inside the panel.
  useEffect(() => {
    if (!isOpen || !mounted) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
        return;
      }

      if (e.key === "Tab") {
        const panel = panelRef.current;
        if (!panel) return;
        const focusable = getFocusableElements(panel);
        if (focusable.length === 0) {
          e.preventDefault();
          panel.focus();
          return;
        }
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        const active = document.activeElement;

        if (e.shiftKey) {
          if (active === first || !panel.contains(active)) {
            e.preventDefault();
            last.focus();
          }
        } else if (active === last || !panel.contains(active)) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, mounted, onClose]);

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

  const hasCustomPadding = Boolean(bodyClassName && /\bp[xytrbl]?-/.test(bodyClassName));

  const closeButton = (
    <button
      ref={closeButtonRef}
      type="button"
      onClick={onClose}
      aria-label="Đóng"
      className="cursor-pointer rounded-lg p-1.5 text-ink-mute motion-safe:transition-colors motion-safe:duration-150 hover:bg-surface-subtle hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
    >
      <X className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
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
        ref={panelRef}
        tabIndex={-1}
        onMouseDown={() => {
          startedInsidePanelRef.current = true;
        }}
        className={cn(
          "relative flex h-full w-full flex-col border-l border-edgeStrong/80 bg-surface text-ink shadow-2xl focus:outline-none",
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

        <div
          className={cn(
            "bizcare-scroll min-h-0 flex-1 overflow-y-auto bg-surface",
            !hasCustomPadding && "p-5",
            bodyClassName
          )}
        >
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
