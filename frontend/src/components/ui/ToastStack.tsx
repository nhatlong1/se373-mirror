"use client";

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
    "border-emerald-500/25 bg-white/90 text-emerald-800 dark:bg-ink-900/90 dark:text-emerald-300",
  error:
    "border-rose-500/25 bg-white/90 text-rose-700 dark:bg-ink-900/90 dark:text-rose-300",
  warning:
    "border-amber-500/25 bg-white/90 text-amber-800 dark:bg-ink-900/90 dark:text-amber-300",
  info: "border-indigo-500/25 bg-white/90 text-indigo-800 dark:bg-ink-900/90 dark:text-indigo-300",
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
      <svg {...common}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
      </svg>
    );
  }
  if (tone === "error") {
    return (
      <svg {...common}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M9.75 9.75l4.5 4.5m0-4.5l-4.5 4.5M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
      </svg>
    );
  }
  if (tone === "warning") {
    return (
      <svg {...common}>
        <path strokeLinecap="round" strokeLinejoin="round" d="M12 9v3.75m0 3.75h.007M10.34 3.94l-8.4 14.54A1.5 1.5 0 003.24 21h17.52a1.5 1.5 0 001.3-2.52l-8.4-14.54a1.5 1.5 0 00-2.6 0z" />
      </svg>
    );
  }
  return (
    <svg {...common}>
      <path strokeLinecap="round" strokeLinejoin="round" d="M11.25 11.25l.041-.02a.75.75 0 011.063.852l-.708 2.836a.75.75 0 001.063.853l.041-.021M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-9-3.75h.008v.008H12V8.25z" />
    </svg>
  );
}

function Toast({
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
        "pointer-events-auto flex items-start gap-2.5 rounded-2xl border px-3.5 py-3 text-xs shadow-glass backdrop-blur-md",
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
        className="cursor-pointer rounded-md p-0.5 opacity-70 motion-safe:transition-opacity motion-safe:duration-150 hover:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
      >
        <svg fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} aria-hidden="true" className="h-3.5 w-3.5">
          <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
        </svg>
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
