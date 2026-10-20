import React from "react";
import { UI_TEXT } from "@/config/constants";

/**
 * Typing indicator representing AI processing / streaming latency.
 * Được đặt bên trong MessageList (vùng cuộn).
 */
export function TypingIndicator() {
  return (
    <div className="flex items-center gap-1.5">
      <div className="bg-zinc-100 dark:bg-zinc-800 rounded-2xl rounded-bl-none px-3 py-2 flex items-center gap-1">
        <span className="w-1.5 h-1.5 rounded-full bg-zinc-400 animate-bounce [animation-delay:-0.3s]" />
        <span className="w-1.5 h-1.5 rounded-full bg-zinc-400 animate-bounce [animation-delay:-0.15s]" />
        <span className="w-1.5 h-1.5 rounded-full bg-zinc-400 animate-bounce" />
      </div>
      <span className="text-[11px] text-zinc-400">{UI_TEXT.TYPING}</span>
    </div>
  );
}
