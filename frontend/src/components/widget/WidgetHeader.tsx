"use client";

import React from "react";
import { UI_TEXT } from "@/config/constants";

interface WidgetHeaderProps {
  title: string;
  isOnline: boolean;
  onMinimize: () => void;
  onTalkToHuman: () => void;
  onNewChat?: () => void;
}

/**
 * Chat Header with Title, Online Status, Minimize, and "Gặp nhân viên" button.
 * Features hand cursor, color transitions on hover, and active feedback states.
 */
export function WidgetHeader({
  title,
  isOnline,
  onMinimize,
  onTalkToHuman,
  onNewChat,
}: WidgetHeaderProps) {
  return (
    <div className="flex items-center justify-between gap-2 px-4 py-3 bg-gradient-to-r from-zinc-900 via-zinc-900 to-zinc-950 text-white border-b border-zinc-800/80 select-none">
      {/* Brand & Status Section */}
      <div className="flex min-w-0 items-center gap-2.5">
        {/* Sleek AI / Brand Avatar badge */}
        <div className="relative shrink-0 w-8 h-8 rounded-full bg-gradient-to-tr from-blue-600 to-indigo-500 flex items-center justify-center shadow-inner border border-white/10">
          <svg
            className="w-4 h-4 text-white"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={2}
            aria-hidden="true"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"
            />
          </svg>

          {/* Glowing pulse online indicator dot */}
          <span className="absolute -bottom-0.5 -right-0.5 flex h-2.5 w-2.5">
            {isOnline && (
              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
            )}
            <span
              className={`relative inline-flex rounded-full h-2.5 w-2.5 border-2 border-zinc-900 ${
                isOnline ? "bg-emerald-500" : "bg-zinc-500"
              }`}
            />
          </span>
        </div>

        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold leading-tight text-white tracking-tight">
            {title}
          </h3>
          <p className="truncate text-[11px] text-zinc-400 font-normal">
            {isOnline ? UI_TEXT.ONLINE_STATUS : UI_TEXT.OFFLINE_STATUS}
          </p>
        </div>
      </div>

      {/* Action Buttons Section */}
      <div className="flex shrink-0 items-center gap-1.5">
        {/* "Gặp nhân viên" Button */}
        <button
          type="button"
          onClick={onTalkToHuman}
          title={UI_TEXT.TALK_TO_HUMAN_HINT}
          className="cursor-pointer whitespace-nowrap text-xs font-medium px-2 py-1 rounded-lg bg-zinc-800/90 hover:bg-blue-600 active:bg-blue-700 text-zinc-200 hover:text-white border border-zinc-700/60 hover:border-blue-500 transition-all duration-200 ease-out hover:scale-105 active:scale-95 shadow-sm hover:shadow-blue-500/20 flex items-center gap-1"
        >
          <svg
            className="w-3.5 h-3.5 text-zinc-400 group-hover:text-white transition-colors"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={2}
            aria-hidden="true"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M18.364 5.636l-3.536 3.536m0 5.656l3.536 3.536M9.172 9.172L5.636 5.636m3.536 9.192l-3.536 3.536M21 12a9 9 0 11-18 0 9 9 0 0118 0zm-5 0a4 4 0 11-8 0 4 4 0 018 0z"
            />
          </svg>
          <span>{UI_TEXT.TALK_TO_HUMAN}</span>
        </button>

        {/* New Chat Button */}
        {onNewChat && (
          <button
            type="button"
            onClick={onNewChat}
            title="Bắt đầu cuộc trò chuyện mới"
            aria-label="Cuộc trò chuyện mới"
            className="cursor-pointer w-7 h-7 rounded-lg flex items-center justify-center text-zinc-400 hover:text-white hover:bg-zinc-800/90 active:bg-zinc-700/90 transition-all duration-200"
          >
            <svg
              className="w-3.5 h-3.5"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={2}
            >
              <path strokeLinecap="round" strokeLinejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
            </svg>
          </button>
        )}

        {/* Minimize Button */}
        <button
          type="button"
          onClick={onMinimize}
          aria-label={UI_TEXT.MINIMIZE}
          title={UI_TEXT.MINIMIZE}
          className="cursor-pointer w-7 h-7 rounded-lg flex items-center justify-center text-zinc-400 hover:text-white hover:bg-zinc-800/90 active:bg-zinc-700/90 transition-all duration-200 ease-out hover:scale-110 active:scale-90"
        >
          <svg
            className="w-4 h-4"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={2.5}
            aria-hidden="true"
          >
            <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 12h-15" />
          </svg>
        </button>
      </div>
    </div>
  );
}
