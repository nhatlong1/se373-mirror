"use client";

import React, { useEffect, useRef, useState } from "react";
import { CHAT_CONSTANTS, UI_TEXT } from "@/config/constants";

interface ChatInputProps {
  onSend: (message: string) => void;
  disabled?: boolean;
}

/**
 * Chat input field: Enter để gửi (hành vi sẵn có của <form>), khoá khi đang chờ trả lời.
 * Không tự bắt phím Enter: bộ gõ tiếng Việt có thể đang ghép chữ, bắt Enter sớm sẽ gửi thiếu chữ.
 */
export function ChatInput({ onSend, disabled = false }: ChatInputProps) {
  const [text, setText] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const hasSentRef = useRef(false);

  // Ô nhập bị khoá lúc chờ trả lời nên mất con trỏ; trả lời xong thì đặt con trỏ lại để khách gõ tiếp.
  // Chỉ làm sau khi khách đã gửi tin, để không giành con trỏ của trang web lúc vừa tải.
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

  return (
    <form onSubmit={handleSubmit} className="p-3 border-t border-zinc-200 dark:border-zinc-800 flex items-center gap-2">
      {/* text-base (16px): iPhone tự phóng to trang khi bấm vào ô nhập có chữ nhỏ hơn 16px */}
      <input
        ref={inputRef}
        type="text"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={UI_TEXT.INPUT_PLACEHOLDER}
        aria-label={UI_TEXT.INPUT_LABEL}
        maxLength={CHAT_CONSTANTS.MAX_MESSAGE_LENGTH}
        disabled={disabled}
        className="min-w-0 flex-1 bg-zinc-100 dark:bg-zinc-800 text-zinc-900 dark:text-zinc-100 text-base px-3.5 py-2 rounded-xl outline-none focus:ring-2 focus:ring-blue-500 disabled:opacity-50"
      />
      <button
        type="submit"
        disabled={disabled || !text.trim()}
        className="w-9 h-9 shrink-0 rounded-xl bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white flex items-center justify-center transition-colors"
        aria-label={UI_TEXT.SEND}
        title={UI_TEXT.SEND}
      >
        <span className="text-sm font-bold" aria-hidden="true">
          ➤
        </span>
      </button>
    </form>
  );
}
