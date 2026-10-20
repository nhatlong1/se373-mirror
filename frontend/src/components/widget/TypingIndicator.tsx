import React from "react";

/**
 * Typing indicator representing AI processing / streaming latency.
 */
export function TypingIndicator() {
  return (
    <div className="flex items-center gap-1.5 px-4 py-2">
      <div className="bg-zinc-100 dark:bg-zinc-800 rounded-2xl rounded-bl-none px-3 py-2 flex items-center gap-1">
        <span className="w-1.5 h-1.5 rounded-full bg-zinc-400 animate-bounce [animation-delay:-0.3s]" />
        <span className="w-1.5 h-1.5 rounded-full bg-zinc-400 animate-bounce [animation-delay:-0.15s]" />
        <span className="w-1.5 h-1.5 rounded-full bg-zinc-400 animate-bounce" />
      </div>
      <span className="text-[11px] text-zinc-400">BizCare AI is typing...</span>
    </div>
  );
}
