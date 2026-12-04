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
 * Brand gradient matches the design tokens (#6366F1 -> #8B5CF6).
 */
export function WidgetHeader({
  title,
  isOnline,
  onMinimize,
  onTalkToHuman,
  onNewChat,
}: WidgetHeaderProps) {
  return (
    <div className="flex select-none items-center justify-between gap-2 border-b border-white/10 bg-gradient-to-r from-[#6366F1] to-[#8B5CF6] px-4 py-3 text-white">
      {/* Brand & Status Section */}
      <div className="flex min-w-0 items-center gap-2.5">
        {/* Sleek AI / Brand Avatar badge */}
        <div className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-white/20 bg-white/15 shadow-inner backdrop-blur-sm">
          <svg
            className="h-4 w-4 text-white"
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

          {/* Solid online status dot (no infinite beacon) */}
          <span
            className={`absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-[#6d59f6] ${
              isOnline ? "bg-emerald-400" : "bg-slate-400"
            }`}
            aria-hidden="true"
          />
        </div>

        <div className="min-w-0">
          <h3 className="truncate text-sm font-semibold leading-tight tracking-tight text-white">
            {title}
          </h3>
          <p className="truncate text-[11px] font-normal text-indigo-100">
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
          className="inline-flex cursor-pointer items-center gap-1 whitespace-nowrap rounded-lg border border-white/20 bg-white/10 px-2 py-1 text-xs font-medium text-white shadow-sm backdrop-blur-sm motion-safe:transition-[background-color,border-color,box-shadow] motion-safe:duration-200 hover:border-white/40 hover:bg-white/20 hover:shadow-glow focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/90"
        >
          <svg
            className="h-3.5 w-3.5 text-indigo-100"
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
            className="flex h-7 w-7 cursor-pointer items-center justify-center rounded-lg text-indigo-100 motion-safe:transition-[background-color,color,transform] motion-safe:duration-200 hover:bg-white/15 hover:text-white motion-safe:hover:scale-[1.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/90"
          >
            <svg
              className="h-3.5 w-3.5"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={2}
              aria-hidden="true"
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
          className="flex h-7 w-7 cursor-pointer items-center justify-center rounded-lg text-indigo-100 motion-safe:transition-[background-color,color,transform] motion-safe:duration-200 hover:bg-white/15 hover:text-white motion-safe:hover:scale-[1.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/90"
        >
          <svg
            className="h-4 w-4"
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
