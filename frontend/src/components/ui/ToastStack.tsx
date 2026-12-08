"use client";
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { UI_LABELS } from "@/config/constants";
import { cn } from "@/utils";

export type ToastTone = "success" | "error" | "info" | "warning";

export interface ToastItem {
  id: string;
  tone: ToastTone;
  message: string;
}

const TONE_STYLES: Record<ToastTone, string> = {
  success:
    "border-accent/30 bg-surface text-accent",
  error:
    "border-status-urgent/30 bg-surface text-status-urgent",
  warning:
    "border-status-high/30 bg-surface text-status-high",
  info: "border-accent/30 bg-surface text-accent",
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
  dismissRef.current = onDismiss;

  useEffect(() => {
    const timeout = window.setTimeout(
      () => dismissRef.current(toast.id),
      toast.tone === "error" ? 7000 : 5000
    );
    return () => window.clearTimeout(timeout);
  }, [toast.id, toast.tone]);

  return (
    <div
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
        className="cursor-pointer rounded-md p-0.5 opacity-70 motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/40"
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
      aria-live="polite"
      aria-atomic="false"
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

  const push = useCallback((tone: ToastTone, message: string) => {
    toastSequence += 1;
    const id = `toast-${toastSequence}`;
    setToasts((prev) => [...prev.slice(-3), { id, tone, message }]);
    return id;
  }, []);

  const clear = useCallback(() => setToasts([]), []);

  return { toasts, push, dismiss, clear };
}
