import { Sparkles } from "lucide-react";
import React from "react";
import { UI_TEXT } from "@/config/constants";

/**
 * Mandatory AI disclosure banner. It stays visually quiet so the first thing
 * customers notice is the conversation, not another colored bar.
 */
export function AiNoticeBanner() {
  return (
    <div className="flex select-none items-center justify-center gap-1.5 border-b border-[var(--w-border)] bg-[var(--widget-accent-soft)] px-4 py-2">
      <Sparkles className="h-3.5 w-3.5 shrink-0 text-[var(--w-accent-ink)]" strokeWidth={1.8} aria-hidden="true" />
      <p className="text-[11px] font-medium tracking-[0.01em] text-[var(--w-accent-ink)]">
        {UI_TEXT.AI_NOTICE}
      </p>
    </div>
  );
}