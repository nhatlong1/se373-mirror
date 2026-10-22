"use client";

import React from "react";
import { UI_TEXT } from "@/config/constants";
import { cn } from "@/lib/utils";

interface WidgetLauncherProps {
  onClick: () => void;
  /** Ẩn đi khi khung chat đang mở */
  isHidden?: boolean;
}

/**
 * Floating launcher button anchored at bottom-right corner.
 * Features smooth spring animation, hand cursor, vibrant gradient hover,
 * and a subtle beacon ping when closed.
 */
export function WidgetLauncher({ onClick, isHidden = false }: WidgetLauncherProps) {
  return (
    <div className="relative group">
      {/* Subtle pulsing beacon ping to draw attention without being intrusive */}
      {!isHidden && (
        <span
          className="pointer-events-none absolute -inset-1 rounded-full bg-blue-500/30 animate-ping opacity-60"
          aria-hidden="true"
        />
      )}

      <button
        type="button"
        onClick={onClick}
        aria-label={UI_TEXT.OPEN_CHAT}
        title={UI_TEXT.OPEN_CHAT}
        className={cn(
          "relative w-14 h-14 rounded-full flex items-center justify-center cursor-pointer",
          "bg-gradient-to-tr from-blue-600 via-blue-500 to-indigo-600",
          "hover:from-blue-500 hover:via-indigo-500 hover:to-indigo-600 active:from-blue-700 active:to-indigo-700",
          "text-white shadow-xl shadow-blue-500/30 hover:shadow-2xl hover:shadow-blue-500/45",
          "border border-white/20 hover:border-white/40",
          "transition-all duration-300 ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none",
          "hover:scale-110 active:scale-95",
          isHidden
            ? "invisible opacity-0 scale-75 rotate-45 pointer-events-none"
            : "visible opacity-100 scale-100 rotate-0 pointer-events-auto"
        )}
      >
        {/* Crisp Modern Chat Bubble Icon */}
        <svg
          className="w-7 h-7 text-white transition-transform duration-300 group-hover:scale-105"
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

        {/* Small sparkling status dot on the launcher */}
        <span
          className="absolute top-1 right-1 w-3.5 h-3.5 rounded-full bg-emerald-400 border-2 border-white dark:border-zinc-900 shadow-sm"
          aria-hidden="true"
        />
      </button>
    </div>
  );
}
