"use client";

import React, { useEffect, useId, useRef, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { Button, buttonClasses } from "@/components/ui/Button";
import { useFocusTrap } from "@/components/ui/useFocusTrap";
import { cn } from "@/utils";

export interface ConfirmDialogProps {
  isOpen: boolean;
  title: string;
  description: React.ReactNode;
  /** Optional impact callout rendered with semantic status-urgent styling. */
  impact?: React.ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  /** Optional error message displayed inside the dialog when confirmation fails. */
  error?: string | null;
  /**
   * When set, enables typed-slug confirmation mode: the confirm button remains
   * disabled until the user types this exact value (trimmed).
   */
  requireTypedMatch?: string;
  /** Accessible label for the typed confirmation input. */
  typedMatchLabel?: string;
  /** Optional visible prompt above the typed confirmation input. */
  typedMatchPrompt?: React.ReactNode;
  typedMatchPlaceholder?: string;
  busy?: boolean;
  busyLabel?: string;
  onConfirm: () => void | Promise<void>;
  onCancel: () => void;
}

/**
 * Shared accessible confirmation dialog for destructive or high-impact actions.
 *
 * Uses `role="alertdialog"`, `aria-modal="true"`, traps focus via `useFocusTrap`,
 * closes on `Escape` and backdrop click (unless `busy`), locks body scroll while
 * open, and renders an opaque `bg-surface` panel using semantic design tokens.
 */
export function ConfirmDialog(props: ConfirmDialogProps) {
  if (!props.isOpen) return null;
  return (
    <ConfirmDialogContent
      key={props.requireTypedMatch ?? "__default__"}
      {...props}
    />
  );
}

function ConfirmDialogContent({
  title,
  description,
  impact,
  confirmLabel = "Xác nhận",
  cancelLabel = "Hủy",
  error = null,
  requireTypedMatch,
  typedMatchLabel,
  typedMatchPrompt,
  typedMatchPlaceholder,
  busy = false,
  busyLabel = "Đang xử lý...",
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const [typedValue, setTypedValue] = useState("");
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const cancelButtonRef = useRef<HTMLButtonElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const startedInsidePanelRef = useRef(false);

  const titleId = useId();
  const descriptionId = useId();
  const inputId = useId();

  // Lock body scroll while the dialog is open (matches SlideDrawer).
  useEffect(() => {
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previous;
    };
  }, []);

  useFocusTrap(dialogRef, {
    isActive: true,
    initialFocusRef: requireTypedMatch ? inputRef : cancelButtonRef,
    onEscape: busy ? undefined : onCancel,
  });

  const isMatchValid =
    requireTypedMatch === undefined || typedValue.trim() === requireTypedMatch;
  const canConfirm = !busy && isMatchValid;

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!canConfirm) return;
    void onConfirm();
  };

  return (
    <div
      ref={dialogRef}
      role="alertdialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      tabIndex={-1}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) {
          startedInsidePanelRef.current = false;
        }
      }}
      onClick={(e) => {
        if (!busy && e.target === e.currentTarget && !startedInsidePanelRef.current) {
          onCancel();
        }
        startedInsidePanelRef.current = false;
      }}
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 p-4"
    >
      <div
        onMouseDown={() => {
          startedInsidePanelRef.current = true;
        }}
        className={cn(
          "relative max-h-[calc(100vh-2rem)] w-full max-w-md overflow-y-auto rounded-xl border border-edgeStrong/80 bg-surface p-6 text-ink shadow-popover",
          "motion-safe:animate-popover motion-reduce:transition-none"
        )}
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="flex items-start gap-3">
            <div
              aria-hidden="true"
              className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-status-urgent/30 bg-status-urgent/10 text-status-urgent"
            >
              <AlertTriangle className="h-4 w-4" strokeWidth={2} />
            </div>
            <div className="min-w-0 flex-1 space-y-1.5">
              <h2
                id={titleId}
                className="text-[15px] font-semibold tracking-tight text-ink"
              >
                {title}
              </h2>
              <div
                id={descriptionId}
                className="text-xs leading-relaxed text-ink-soft"
              >
                {description}
              </div>
            </div>
          </div>

          {impact && (
            <div className="rounded-lg border border-status-urgent/30 bg-status-urgent/[0.06] px-3.5 py-2.5 text-xs leading-relaxed text-status-urgent">
              {impact}
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="rounded-lg border border-status-urgent/30 bg-status-urgent/[0.08] px-3.5 py-2.5 text-xs leading-relaxed text-status-urgent"
            >
              {error}
            </div>
          )}

          {requireTypedMatch !== undefined && (
            <div className="space-y-1.5">
              <label
                htmlFor={inputId}
                className="block text-xs leading-relaxed text-ink-soft"
              >
                {typedMatchPrompt ?? (
                  <>
                    Nhập chính xác{" "}
                    <strong className="font-mono text-ink">
                      {requireTypedMatch}
                    </strong>{" "}
                    để xác nhận:
                  </>
                )}
              </label>
              <input
                ref={inputRef}
                id={inputId}
                type="text"
                value={typedValue}
                onChange={(e) => setTypedValue(e.target.value)}
                placeholder={typedMatchPlaceholder ?? requireTypedMatch}
                aria-label={typedMatchLabel}
                disabled={busy}
                autoComplete="off"
                spellCheck={false}
                className="w-full rounded-lg border border-edgeControl bg-surface px-3 py-2 font-mono text-sm text-ink placeholder:text-ink-mute motion-safe:transition-[border-color,box-shadow] motion-safe:duration-150 hover:border-edgeStrong focus-visible:border-accent bizcare-focus disabled:opacity-60"
              />
            </div>
          )}

          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-edgeHair pt-4">
            <button
              ref={cancelButtonRef}
              type="button"
              disabled={busy}
              onClick={onCancel}
              className={buttonClasses({ variant: "outline", size: "md" })}
            >
              {cancelLabel}
            </button>
            <Button
              type="submit"
              variant="danger"
              size="md"
              disabled={!canConfirm}
            >
              {busy ? busyLabel : confirmLabel}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
