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

function initialsOf(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((word) => word[0])
    .join("")
    .toUpperCase();
}

/**
 * Widget header: a quiet, paper-toned concierge bar with the business monogram,
 * a live status line and the two actions a customer needs (human support, new chat).
 */
export function WidgetHeader({
  title,
  isOnline,
  onMinimize,
  onTalkToHuman,
  onNewChat,
}: WidgetHeaderProps) {
  return (
    <div className="flex select-none items-center justify-between gap-2 border-b border-[#E7E1D5] bg-[#FBF9F4] px-3.5 py-3">
      <div className="flex min-w-0 items-center gap-2.5">
        <div className="relative flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[var(--widget-accent-soft)] ring-1 ring-[#E7E1D5]">
          <span className="text-[12px] font-bold tracking-tight text-[var(--widget-accent)]">
            {initialsOf(title)}
          </span>
        </div>

        <div className="min-w-0">
          <h3 className="truncate text-[15px] font-semibold leading-tight tracking-[-0.01em] text-[#23261F]">
            {title}
          </h3>
          <p className="mt-0.5 flex items-center gap-1.5 whitespace-nowrap text-[11px] font-medium text-[#6F695F]">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                isOnline ? "bg-emerald-500" : "bg-stone-400"
              }`}
              aria-hidden="true"
            />
            {isOnline ? UI_TEXT.ONLINE_STATUS : UI_TEXT.OFFLINE_STATUS}
          </p>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-0.5">
        <button
          type="button"
          onClick={onTalkToHuman}
          title={UI_TEXT.TALK_TO_HUMAN_HINT}
          aria-label={UI_TEXT.TALK_TO_HUMAN}
          className="inline-flex cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-full border border-[#DED8CC] bg-white/70 px-2 py-1.5 text-[11px] font-semibold text-[#5D5A52] motion-safe:transition-[background-color,border-color,color,box-shadow] motion-safe:duration-200 hover:border-[color:var(--widget-accent)] hover:text-[var(--widget-accent)] hover:shadow-[0_4px_12px_-6px_rgba(35,38,31,0.25)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)] focus-visible:ring-offset-2 focus-visible:ring-offset-[#FBF9F4]"
        >
          <svg
            className="h-3.5 w-3.5"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={1.8}
            aria-hidden="true"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M12 12a4 4 0 100-8 4 4 0 000 8zm-7 9a7 7 0 1114 0"
            />
          </svg>
          <span>{UI_TEXT.TALK_TO_HUMAN}</span>
        </button>

        {onNewChat && (
          <button
            type="button"
            onClick={onNewChat}
            title="Bắt đầu cuộc trò chuyện mới"
            aria-label="Cuộc trò chuyện mới"
            className="hidden h-8 w-8 cursor-pointer items-center justify-center rounded-full text-[#6F695F] motion-safe:transition-[background-color,color,transform] motion-safe:duration-200 hover:bg-[var(--widget-accent-soft)] hover:text-[var(--widget-accent)] motion-safe:hover:scale-[1.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)] focus-visible:ring-offset-2 focus-visible:ring-offset-[#FBF9F4] min-[420px]:flex"
          >
            <svg
              className="h-3.5 w-3.5"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={1.9}
              aria-hidden="true"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
              />
            </svg>
          </button>
        )}

        <button
          type="button"
          onClick={onMinimize}
          aria-label={UI_TEXT.MINIMIZE}
          title={UI_TEXT.MINIMIZE}
          className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-full text-[#6F695F] motion-safe:transition-[background-color,color,transform] motion-safe:duration-200 hover:bg-[var(--widget-accent-soft)] hover:text-[var(--widget-accent)] motion-safe:hover:scale-[1.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)] focus-visible:ring-offset-2 focus-visible:ring-offset-[#FBF9F4]"
        >
          <svg
            className="h-4 w-4"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={2.2}
            aria-hidden="true"
          >
            <path strokeLinecap="round" strokeLinejoin="round" d="M19.5 12h-15" />
          </svg>
        </button>
      </div>
    </div>
  );
}