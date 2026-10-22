import React from "react";
import { UI_TEXT } from "@/config/constants";

/**
 * Mandatory AI disclosure banner (fixed under header, decoupled from scrollable message log).
 */
export function AiNoticeBanner() {
  return (
    <div className="bg-amber-500/[0.08] dark:bg-amber-500/[0.12] border-b border-amber-500/20 px-3 py-1.5 flex items-center justify-center gap-1.5 select-none">
      <svg
        className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 shrink-0"
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={2}
        aria-hidden="true"
      >
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"
        />
      </svg>
      <p className="text-[11px] font-medium text-amber-700 dark:text-amber-300 tracking-tight">
        {UI_TEXT.AI_NOTICE}
      </p>
    </div>
  );
}
