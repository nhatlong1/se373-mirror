import React from "react";
import { UI_TEXT } from "@/config/constants";

interface TypingIndicatorProps {
  statusText?: string | null;
}

function stripTrailingDots(text: string): string {
  return text.trim().replace(/[.…]+$/, "");
}

/**
 * Typing indicator representing AI processing / streaming latency.
 */
export function TypingIndicator({ statusText }: TypingIndicatorProps) {
  const baseText = stripTrailingDots(statusText || UI_TEXT.TYPING);

  return (
    <div className="flex items-center gap-2 py-1">
      <div
        aria-hidden="true"
        className="flex items-center gap-1.5 rounded-[18px] rounded-bl-[6px] border border-[var(--w-border)] bg-[var(--w-surface)] px-3.5 py-2.5 shadow-[0_1px_2px_rgba(0,0,0,0.06)]"
      >
        <span
          className="bizcare-typing-dot h-2 w-2 rounded-full bg-[var(--w-accent-ink)]"
          style={{ animationDelay: "0ms" }}
        />
        <span
          className="bizcare-typing-dot h-2 w-2 rounded-full bg-[var(--w-accent-ink)]"
          style={{ animationDelay: "160ms" }}
        />
        <span
          className="bizcare-typing-dot h-2 w-2 rounded-full bg-[var(--w-accent-ink)]"
          style={{ animationDelay: "320ms" }}
        />
      </div>
      <span className="select-none text-[10.5px] font-medium text-[var(--w-ink-mute)]">
        {baseText}
        <span aria-hidden="true" className="ml-[1px] inline-flex">
          <span className="bizcare-dot [animation-delay:0ms]">.</span>
          <span className="bizcare-dot [animation-delay:200ms]">.</span>
          <span className="bizcare-dot [animation-delay:400ms]">.</span>
        </span>
      </span>
    </div>
  );
}