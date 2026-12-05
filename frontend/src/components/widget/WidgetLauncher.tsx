"use client";

import React from "react";
import { UI_TEXT } from "@/config/constants";
import { cn } from "@/utils";

interface WidgetLauncherProps {
  onClick: () => void;
  /** Ẩn đi khi khung chat đang mở */
  isHidden?: boolean;
}

/**
 * Floating launcher: a solid tenant-accent disc with a small online marker.
 * The label uses the native `title` tooltip because any HTML tooltip above the
 * disc would be clipped by the collapsed iframe boundary.
 */
export function WidgetLauncher({ onClick, isHidden = false }: WidgetLauncherProps) {
  return (
    <div className={cn("relative", isHidden && "pointer-events-none")}>
      <button
        type="button"
        onClick={onClick}
        aria-label={UI_TEXT.OPEN_CHAT}
        title={UI_TEXT.OPEN_CHAT}
        className={cn(
          "relative flex h-14 w-14 cursor-pointer items-center justify-center rounded-full",
          "bg-[var(--widget-accent)] text-white",
          "border border-white/60 shadow-[0_18px_40px_-12px_var(--widget-accent)]",
          "motion-safe:transition-[transform,box-shadow,opacity] motion-safe:duration-300 motion-safe:ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none",
          "hover:scale-[1.04] hover:shadow-[0_22px_48px_-12px_var(--widget-accent)] active:scale-95",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)] focus-visible:ring-offset-2 focus-visible:ring-offset-white",
          isHidden
            ? "invisible scale-75 rotate-45 opacity-0 pointer-events-none"
            : "visible scale-100 rotate-0 opacity-100 pointer-events-auto"
        )}
      >
        <svg
          className="h-6 w-6 text-white"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={1.8}
          aria-hidden="true"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M8 10.5h8m-8 4h5m-8.5 5.5l1.6-3.2A8.5 8.5 0 1119.5 12a8.5 8.5 0 01-8.5 8.5H4.5v-.5z"
          />
        </svg>

        <span
          className="absolute right-0.5 top-0.5 h-3.5 w-3.5 rounded-full border-2 border-[#FBF9F4] bg-emerald-400 shadow-sm"
          aria-hidden="true"
        />
      </button>
    </div>
  );
}