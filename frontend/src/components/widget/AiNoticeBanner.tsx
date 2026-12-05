import React from "react";
import { UI_TEXT } from "@/config/constants";

/**
 * Mandatory AI disclosure banner. It stays visually quiet so the first thing
 * customers notice is the conversation, not another colored bar.
 */
export function AiNoticeBanner() {
  return (
    <div className="flex select-none items-center justify-center gap-1.5 border-b border-[#E7E1D5] bg-[var(--widget-accent-soft)] px-4 py-2">
      <svg
        className="h-3.5 w-3.5 shrink-0 text-[var(--widget-accent)]"
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={1.8}
        aria-hidden="true"
      >
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          d="M12 3l1.4 4.1L17.5 8.5l-4.1 1.4L12 14l-1.4-4.1L6.5 8.5l4.1-1.4L12 3zm6.5 10l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8.8-2.2z"
        />
      </svg>
      <p className="text-[11px] font-medium tracking-[0.01em] text-[var(--widget-accent)]">
        {UI_TEXT.AI_NOTICE}
      </p>
    </div>
  );
}