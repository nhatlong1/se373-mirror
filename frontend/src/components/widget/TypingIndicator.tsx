import React from "react";
import { UI_TEXT } from "@/config/constants";

/**
 * Typing indicator representing AI processing / streaming latency.
 */
export function TypingIndicator() {
  return (
    <div className="flex items-center gap-2 py-1">
      <div className="bg-zinc-100 dark:bg-zinc-800 border border-zinc-200/70 dark:border-zinc-700/60 rounded-2xl rounded-bl-sm px-3.5 py-2.5 flex items-center gap-1.5 shadow-sm">
        <span className="w-2 h-2 rounded-full bg-blue-500 animate-bounce [animation-delay:-0.3s]" />
        <span className="w-2 h-2 rounded-full bg-indigo-500 animate-bounce [animation-delay:-0.15s]" />
        <span className="w-2 h-2 rounded-full bg-blue-400 animate-bounce" />
      </div>
      <span className="text-[11px] text-zinc-400 dark:text-zinc-500 select-none font-medium animate-pulse">
        {UI_TEXT.TYPING}
      </span>
    </div>
  );
}
