"use client";

import React from "react";
import { UI_TEXT } from "@/config/constants";

interface WidgetHeaderProps {
  title: string;
  isOnline: boolean;
  onMinimize: () => void;
  onTalkToHuman: () => void;
}

/**
 * Chat Header with Title, Online Status, Minimize, and "Gặp nhân viên" button (luôn hiện).
 */
export function WidgetHeader({
  title,
  isOnline,
  onMinimize,
  onTalkToHuman,
}: WidgetHeaderProps) {
  return (
    <div className="flex items-center justify-between gap-2 px-4 py-3 bg-zinc-900 text-white border-b border-zinc-800">
      <div className="flex min-w-0 items-center gap-2">
        <span
          className={`w-2.5 h-2.5 shrink-0 rounded-full ${
            isOnline ? "bg-emerald-500 animate-pulse" : "bg-zinc-500"
          }`}
        />
        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold leading-tight">{title}</h3>
          <p className="truncate text-[11px] text-zinc-400">
            {isOnline ? UI_TEXT.ONLINE_STATUS : UI_TEXT.OFFLINE_STATUS}
          </p>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <button
          type="button"
          onClick={onTalkToHuman}
          className="whitespace-nowrap text-xs px-2 py-1 rounded bg-zinc-800 hover:bg-zinc-700 text-zinc-200 transition-colors"
          title={UI_TEXT.TALK_TO_HUMAN_HINT}
        >
          {UI_TEXT.TALK_TO_HUMAN}
        </button>

        <button
          type="button"
          onClick={onMinimize}
          className="text-zinc-400 hover:text-white p-1 rounded transition-colors"
          aria-label={UI_TEXT.MINIMIZE}
          title={UI_TEXT.MINIMIZE}
        >
          ─
        </button>
      </div>
    </div>
  );
}
