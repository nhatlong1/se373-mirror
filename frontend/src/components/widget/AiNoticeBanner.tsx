import React from "react";

/**
 * Mandatory AI disclosure banner.
 */
export function AiNoticeBanner() {
  return (
    <div className="bg-amber-500/10 border-b border-amber-500/20 px-3 py-1.5 text-center">
      <p className="text-[11px] font-medium text-amber-600 dark:text-amber-400">
        🤖 You are chatting with an AI assistant
      </p>
    </div>
  );
}
