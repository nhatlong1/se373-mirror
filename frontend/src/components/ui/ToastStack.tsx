"use client";
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { iconTargetClasses } from "@/components/ui/Button";
import { UI_LABELS } from "@/config/constants";
import { cn } from "@/utils";

export type ToastTone = "success" | "error" | "info" | "warning";

export interface ToastItem {
  id: string;
  tone: ToastTone;
  message: string;
  /** When true, the toast stays visible until explicitly dismissed by the user. */
  persistent?: boolean;
}

export const MAX_NON_ERROR_TOASTS = 3;

export function appendToastCapped(
  prev: ToastItem[],
  next: ToastItem,
  maxNonError: number = MAX_NON_ERROR_TOASTS
): ToastItem[] {
  const combined = [...prev, next];
  let nonErrorCount = combined.filter((t) => t.tone !== "error").length;
  if (nonErrorCount <= maxNonError) {
    return combined;
  }
  const result: ToastItem[] = [];
  for (const item of combined) {
    if (item.tone !== "error" && nonErrorCount > maxNonError) {
      nonErrorCount -= 1;
      continue;
    }
    result.push(item);
  }
  return result;
}

const TONE_STYLES: Record<ToastTone, string> = {
  success:
    "border-status-success/30 bg-surface text-status-success",
  error:
    "border-status-urgent/30 bg-surface text-status-urgent",
  warning:
    "border-status-high/30 bg-surface text-status-high",
  info: "border-accent/30 bg-surface text-accent-ink",
};

function ToastIcon({ tone }: { tone: ToastTone }) {
  const common = {
    fill: "none",
    viewBox: "0 0 24 24",
    stroke: "currentColor",
    strokeWidth: 2,
    "aria-hidden": true,
    className: "h-4 w-4 shrink-0",
  } as const;
  if (tone === "success") {
    return (
      <CheckCircle2 {...common} />
    );
  }
  if (tone === "error") {
    return (
      <XCircle {...common} />
    );
  }
  if (tone === "warning") {
    return (
      <AlertTriangle {...common} />
    );
  }
  return (
    <Info {...common} />
  );
}

export function Toast({
  toast,
  onDismiss,
}: {
  toast: ToastItem;
  onDismiss: (id: string) => void;
}) {
  const dismissRef = useRef(onDismiss);
  useEffect(() => {
    dismissRef.current = onDismiss;
  }, [onDismiss]);

  const isPersistent = Boolean(toast.persistent);
  const durationMs = toast.tone === "error" ? 7000 : 5000;
  const remainingRef = useRef(durationMs);
  const startedAtRef = useRef<number | null>(null);
  const timerRef = useRef<number | null>(null);
  const isHoveredRef = useRef(false);
  const isFocusedRef = useRef(false);

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const startTimer = useCallback(() => {
    if (isPersistent || timerRef.current !== null || isHoveredRef.current || isFocusedRef.current) {
      return;
    }
    const remaining = remainingRef.current;
    if (remaining <= 0) {
      dismissRef.current(toast.id);
      return;
    }
    startedAtRef.current = Date.now();
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      startedAtRef.current = null;
      remainingRef.current = 0;
      dismissRef.current(toast.id);
    }, remaining);
  }, [isPersistent, toast.id]);

  const pauseTimer = useCallback(() => {
    if (isPersistent || timerRef.current === null) return;
    clearTimer();
    if (startedAtRef.current !== null) {
      const elapsed = Date.now() - startedAtRef.current;
      remainingRef.current = Math.max(0, remainingRef.current - elapsed);
      startedAtRef.current = null;
    }
  }, [isPersistent, clearTimer]);

  useEffect(() => {
    remainingRef.current = durationMs;
    startedAtRef.current = null;
    isHoveredRef.current = false;
    isFocusedRef.current = false;
    if (!isPersistent) {
      startTimer();
    }
    return () => {
      clearTimer();
    };
  }, [toast.id, durationMs, isPersistent, startTimer, clearTimer]);

  const handleMouseEnter = () => {
    isHoveredRef.current = true;
    pauseTimer();
  };

  const handleMouseLeave = () => {
    isHoveredRef.current = false;
    startTimer();
  };

  const handleFocus = () => {
    isFocusedRef.current = true;
    pauseTimer();
  };

  const handleBlur = (event: React.FocusEvent<HTMLDivElement>) => {
    if (event.currentTarget.contains(event.relatedTarget as Node | null)) {
      return;
    }
    isFocusedRef.current = false;
    startTimer();
  };

  return (
    <div
      role={toast.tone === "error" ? "alert" : "status"}
      aria-atomic="true"
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
      onFocus={handleFocus}
      onFocusCapture={handleFocus}
      onBlur={handleBlur}
      className={cn(
        "pointer-events-auto flex items-start gap-2.5 rounded-xl border px-3.5 py-3 text-xs shadow-popover",
        "motion-safe:animate-enter",
        TONE_STYLES[toast.tone]
      )}
    >
      <ToastIcon tone={toast.tone} />
      <p className="flex-1 leading-relaxed">{toast.message}</p>
      <button
        type="button"
        onClick={() => onDismiss(toast.id)}
        aria-label={UI_LABELS.CLOSE_NOTICE}
        className={iconTargetClasses(
          "-mr-1 -mt-0.5 shrink-0 cursor-pointer rounded-md p-1 opacity-70 motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-100 bizcare-focus"
        )}
      >
        <X className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
      </button>
    </div>
  );
}

export function ToastStack({
  toasts,
  onDismiss,
  className,
}: {
  toasts: ToastItem[];
  onDismiss: (id: string) => void;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "pointer-events-none fixed bottom-4 right-4 z-[70] flex w-[min(92vw,22rem)] flex-col gap-2",
        className
      )}
    >
      {toasts.map((toast) => (
        <Toast key={toast.id} toast={toast} onDismiss={onDismiss} />
      ))}
    </div>
  );
}

let toastSequence = 0;

/** Small toast queue helper: push + auto-dismiss handled by ToastStack. */
export function useToasts() {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismiss = useCallback((id: string) => {
    setToasts((prev) => prev.filter((toast) => toast.id !== id));
  }, []);

  const push = useCallback(
    (tone: ToastTone, message: string, options?: { persistent?: boolean }) => {
      toastSequence += 1;
      const id = `toast-${toastSequence}`;
      const next: ToastItem = {
        id,
        tone,
        message,
        ...(options?.persistent ? { persistent: true } : {}),
      };
      setToasts((prev) => appendToastCapped(prev, next));
      return id;
    },
    []
  );

  const clear = useCallback(() => setToasts([]), []);

  return { toasts, push, dismiss, clear };
}
