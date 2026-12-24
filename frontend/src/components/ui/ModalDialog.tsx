"use client";

import React, { useId, useRef } from "react";
import { cn } from "@/utils";
import { useFocusTrap } from "./useFocusTrap";

export interface ModalDialogRenderContext {
  /** Generated heading ID wired to `aria-labelledby` on the dialog container (WCAG ARIA16). */
  titleId: string;
}

export interface ModalDialogProps {
  isOpen: boolean;
  onClose: () => void;
  /**
   * Overlay positioning:
   * - `"fixed"` (default): viewport-wide modal overlay.
   * - `"absolute"`: container-scoped modal overlay (e.g. inside the chat widget).
   */
  containment?: "fixed" | "absolute";
  /** Prevent Escape key and backdrop dismissal (e.g. while an upload is in progress). */
  disableDismiss?: boolean;
  /** Allow clicking the backdrop to dismiss the modal (default: true). */
  closeOnBackdropClick?: boolean;
  /** Optional heading rendered automatically with `id={titleId}` when not using a custom header. */
  title?: React.ReactNode;
  titleClassName?: string;
  /** Optional `aria-describedby` ID. */
  ariaDescribedBy?: string;
  /** Extra classes merged onto the backdrop wrapper. */
  backdropClassName?: string;
  /** Optional inline styles for the backdrop wrapper. */
  backdropStyle?: React.CSSProperties;
  /** Classes applied to the dialog panel card. */
  panelClassName?: string;
  /** Content or render function receiving `{ titleId }` to bind to the visible heading. */
  children: React.ReactNode | ((ctx: ModalDialogRenderContext) => React.ReactNode);
}

/**
 * Shared accessible modal dialog primitive.
 *
 * Exposes `role="dialog"`, `aria-modal="true"`, and `aria-labelledby` linked to a
 * generated heading ID (`ARIA16`), traps Tab/Shift+Tab focus via `useFocusTrap`,
 * isolates background siblings with `inert`, handles Escape dismissal unless
 * `disableDismiss` is set, and restores focus to the trigger on close.
 */
const DEFAULT_BACKDROP_CLASS = "bg-black/60";
const DEFAULT_PANEL_CLASS =
  "relative max-h-[calc(100vh-2rem)] w-full max-w-lg overflow-y-auto rounded-xl border border-edgeStrong/80 bg-surface p-6 text-ink shadow-popover motion-safe:animate-popover";

export function ModalDialog({
  isOpen,
  onClose,
  containment = "fixed",
  disableDismiss = false,
  closeOnBackdropClick = true,
  title,
  titleClassName,
  ariaDescribedBy,
  backdropClassName = DEFAULT_BACKDROP_CLASS,
  backdropStyle,
  panelClassName = DEFAULT_PANEL_CLASS,
  children,
}: ModalDialogProps) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const startedInsidePanelRef = useRef(false);

  useFocusTrap(dialogRef, {
    isActive: isOpen,
    onEscape: disableDismiss ? undefined : onClose,
  });

  if (!isOpen) return null;

  const canBackdropDismiss = closeOnBackdropClick && !disableDismiss;

  return (
    <div
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={ariaDescribedBy}
      tabIndex={-1}
      style={backdropStyle}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) {
          startedInsidePanelRef.current = false;
        }
      }}
      onClick={(e) => {
        if (canBackdropDismiss && e.target === e.currentTarget && !startedInsidePanelRef.current) {
          onClose();
        }
        startedInsidePanelRef.current = false;
      }}
      className={cn(
        containment === "absolute" ? "absolute" : "fixed",
        "inset-0 z-50 flex items-center justify-center p-4",
        backdropClassName
      )}
    >
      <div
        onMouseDown={() => {
          startedInsidePanelRef.current = true;
        }}
        className={panelClassName}
      >
        {title !== undefined && (
          <h2
            id={titleId}
            className={cn("mb-1 pr-8 text-[15px] font-semibold tracking-tight text-ink", titleClassName)}
          >
            {title}
          </h2>
        )}
        {typeof children === "function" ? children({ titleId }) : children}
      </div>
    </div>
  );
}
