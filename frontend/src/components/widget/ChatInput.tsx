"use client";

import React, { useEffect, useRef, useState } from "react";
import { CHAT_CONSTANTS, UI_TEXT } from "@/config/constants";
import { cn } from "@/lib/utils";

interface ChatInputProps {
  onSend: (message: string) => void;
  disabled?: boolean;
}

/**
 * Chat input field with interactive focus transitions,
 * hand cursor on send button, hover color transitions, and keyboard submit.
 */
export function ChatInput({ onSend, disabled = false }: ChatInputProps) {
  const [text, setText] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const hasSentRef = useRef(false);

  // Restore focus to input after reply arrives
  useEffect(() => {
    if (!disabled && hasSentRef.current) {
      inputRef.current?.focus();
    }
  }, [disabled]);

  const handleSubmit = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!text.trim() || disabled) return;
    hasSentRef.current = true;
    onSend(text);
    setText("");
  };

  const isSendDisabled = disabled || !text.trim();

  return (
    <form
      onSubmit={handleSubmit}
      className="p-3 border-t border-zinc-200 dark:border-zinc-800 bg-white/80 dark:bg-zinc-900/80 backdrop-blur-sm flex items-center gap-2"
    >
      {/* text-base (16px) prevents iOS Safari auto-zoom on input focus */}
      <input
        ref={inputRef}
        type="text"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={UI_TEXT.INPUT_PLACEHOLDER}
        aria-label={UI_TEXT.INPUT_LABEL}
        maxLength={CHAT_CONSTANTS.MAX_MESSAGE_LENGTH}
        disabled={disabled}
        className={cn(
          "min-w-0 flex-1 bg-zinc-100/90 dark:bg-zinc-800/90 text-zinc-900 dark:text-zinc-100 text-base px-3.5 py-2.5 rounded-xl outline-none",
          "border border-zinc-200/60 dark:border-zinc-700/60",
          "hover:border-zinc-300 dark:hover:border-zinc-600 focus:border-blue-500 dark:focus:border-blue-400 focus:bg-white dark:focus:bg-zinc-800",
          "focus:ring-4 focus:ring-blue-500/15 transition-all duration-200",
          "disabled:opacity-50 disabled:cursor-not-allowed"
        )}
      />

      {/* Send Button */}
      <button
        type="submit"
        disabled={isSendDisabled}
        aria-label={UI_TEXT.SEND}
        title={UI_TEXT.SEND}
        className={cn(
          "w-10 h-10 shrink-0 rounded-xl flex items-center justify-center transition-all duration-200 ease-out",
          "bg-gradient-to-tr from-blue-600 to-indigo-600 text-white",
          isSendDisabled
            ? "opacity-40 cursor-not-allowed shadow-none"
            : "cursor-pointer hover:from-blue-500 hover:to-indigo-500 active:from-blue-700 active:to-indigo-700 shadow-md shadow-blue-500/20 hover:shadow-lg hover:shadow-blue-500/35 hover:scale-105 active:scale-95"
        )}
      >
        <svg
          className={cn(
            "w-4 h-4 text-white transition-transform duration-200",
            !isSendDisabled && "group-hover:translate-x-0.5 group-hover:-translate-y-0.5"
          )}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2.2}
          aria-hidden="true"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d="M6 12L3.269 3.126A59.768 59.768 0 0121.485 12 59.77 59.77 0 013.27 20.876L5.999 12zm0 0h7.5"
          />
        </svg>
      </button>
    </form>
  );
}
