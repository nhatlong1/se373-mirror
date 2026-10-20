import React from "react";
import { UI_TEXT } from "@/config/constants";

/**
 * Mandatory AI disclosure banner (cố định dưới thanh tiêu đề, không cuộn theo tin nhắn).
 */
export function AiNoticeBanner() {
  return (
    <div className="bg-amber-500/10 border-b border-amber-500/20 px-3 py-1.5 text-center">
      <p className="text-[11px] font-medium text-amber-600 dark:text-amber-400">
        <span aria-hidden="true">🤖 </span>
        {UI_TEXT.AI_NOTICE}
      </p>
    </div>
  );
}
