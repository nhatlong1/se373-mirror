"use client";

import React from "react";

interface WidgetHeaderProps {
  title: string;
  isOnline: boolean;
  isEscalated: boolean;
  onMinimize: () => void;
  onTalkToHuman: () => void;
}

/**
 * Chat Header with Title, Online Status, Minimize, and "Talk to human" button.
 */
export function WidgetHeader({
  title,
  isOnline,
  isEscalated,
  onMinimize,
  onTalkToHuman,
}: WidgetHeaderProps) {
  return (
    <div className="flex items-center justify-between px-4 py-3 bg-zinc-900 text-white border-b border-zinc-800">
      <div className="flex items-center gap-2">
        <span className="w-2.5 h-2.5 rounded-full bg-emerald-500 animate-pulse" />
        <div>
          <h3 className="text-sm font-semibold leading-tight">{title}</h3>
          <p className="text-[11px] text-zinc-400">
            {isOnline ? "Online • AI Helpdesk" : "Offline"}
          </p>
        </div>
      </div>

      <div className="flex items-center gap-2">
        {!isEscalated ? (
          <button
            type="button"
            onClick={onTalkToHuman}
            className="text-xs px-2 py-1 rounded bg-zinc-800 hover:bg-zinc-700 text-zinc-200 transition-colors"
            title="Gặp nhân viên hỗ trợ"
          >
            Talk to human
          </button>
        ) : (
          <span className="text-[11px] text-amber-400 font-medium">Operator requested</span>
        )}

        <button
          type="button"
          onClick={onMinimize}
          className="text-zinc-400 hover:text-white p-1 rounded transition-colors"
          aria-label="Minimize chat"
        >
          ─
        </button>
      </div>
    </div>
  );
}
