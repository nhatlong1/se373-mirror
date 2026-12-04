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
 * Floating launcher button anchored at bottom-right corner.
 * Brand gradient #6366F1 -> #8B5CF6 with a soft hover glow; no infinite beacon.
 */
export function WidgetLauncher({ onClick, isHidden = false }: WidgetLauncherProps) {
  return (
    <div className="group relative">
      <button
        type="button"
        onClick={onClick}
        aria-label={UI_TEXT.OPEN_CHAT}
        title={UI_TEXT.OPEN_CHAT}
        className={cn(
          "relative flex h-14 w-14 cursor-pointer items-center justify-center rounded-full",
          "bg-gradient-to-tr from-[#6366F1] to-[#8B5CF6]",
          "text-white shadow-xl shadow-indigo-500/30 hover:shadow-glow",
          "border border-white/20 hover:border-white/40",
          "transition-all duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none",
          "motion-safe:hover:scale-[1.03] active:scale-95",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2",
          isHidden
            ? "invisible scale-75 rotate-45 opacity-0 pointer-events-none"
            : "visible scale-100 rotate-0 opacity-100 pointer-events-auto"
        )}
      >
        {/* Crisp Modern Chat Bubble Icon */}
        <svg
          className="h-7 w-7 text-white motion-safe:transition-transform motion-safe:duration-300 motion-safe:group-hover:scale-[1.03]"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
          aria-hidden="true"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z"
          />
        </svg>

        {/* Solid online dot */}
        <span
          className="absolute right-1 top-1 h-3.5 w-3.5 rounded-full border-2 border-white bg-emerald-400 shadow-sm"
          aria-hidden="true"
        />
      </button>
    </div>
  );
}
