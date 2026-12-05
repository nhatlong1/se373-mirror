import React from "react";
import { UI_TEXT } from "@/config/constants";

/**
 * Typing indicator representing AI processing / streaming latency.
 */
export function TypingIndicator() {
  return (
    <div className="flex items-center gap-2 py-1">
      <div className="flex items-center gap-1.5 rounded-[18px] rounded-bl-[6px] border border-[#E7E1D5] bg-white px-3.5 py-2.5 shadow-[0_1px_2px_rgba(35,38,31,0.04)]">
        <span className="h-1.5 w-1.5 rounded-full bg-[var(--widget-accent)] opacity-40 motion-safe:animate-bounce [animation-delay:-0.3s]" />
        <span className="h-1.5 w-1.5 rounded-full bg-[var(--widget-accent)] opacity-70 motion-safe:animate-bounce [animation-delay:-0.15s]" />
        <span className="h-1.5 w-1.5 rounded-full bg-[var(--widget-accent)] motion-safe:animate-bounce" />
      </div>
      <span className="select-none text-[10.5px] font-medium text-[#6F695F]">
        {UI_TEXT.TYPING}
      </span>
    </div>
  );
}