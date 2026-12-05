"use client";

import React, { useEffect, useRef, useState } from "react";
import { CHAT_CONSTANTS, UI_TEXT } from "@/config/constants";
import { cn } from "@/utils";

interface ChatInputProps {
  onSend: (message: string) => void;
  /**
   * Chỉ khoá ô nhập khi widget chưa sẵn sàng. Khi trợ lý đang trả lời, khách
   * vẫn gõ và gửi được — câu hỏi sẽ được xếp hàng trong `useChat`.
   */
  disabled?: boolean;
  /** Trợ lý đang trả lời: hiện nút "Dừng trả lời" cạnh nút gửi */
  isLoading?: boolean;
  /** Huỷ lượt trả lời đang chạy (abort request) */
  onInterrupt?: () => void;
  /** Câu hỏi đang chờ được gửi sau khi trợ lý trả lời xong */
  queuedMessages?: Array<{ id: string; text: string }>;
  onRemoveQueued?: (id: string) => void;
}

/**
 * Chat input: one rounded field and a single accent send button. The field keeps
 * a 16px text size so iOS Safari does not zoom the embedded widget.
 */
export function ChatInput({
  onSend,
  disabled = false,
  isLoading = false,
  onInterrupt,
  queuedMessages = [],
  onRemoveQueued,
}: ChatInputProps) {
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
    <div className="bg-[#FBF9F4]">
      {queuedMessages.length > 0 && (
        <div
          className="mx-3 mb-0 flex max-h-24 flex-col gap-1.5 overflow-y-auto rounded-2xl border border-[#E7E1D5] bg-white/70 px-2.5 py-2"
          aria-label="Câu hỏi đang chờ gửi"
        >
          {queuedMessages.map((item, index) => (
            <div
              key={item.id}
              className="flex items-center gap-2 rounded-full border border-[#EFEAE0] bg-[#FBF9F4] py-1 pl-2.5 pr-1"
            >
              <span
                aria-hidden="true"
                className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-[var(--widget-accent-soft)] text-[9px] font-bold text-[var(--widget-accent)]"
              >
                {index + 1}
              </span>
              <span className="min-w-0 flex-1 truncate text-[12px] text-[#23261F]">
                {item.text}
              </span>
              <span className="hidden shrink-0 text-[10px] font-medium text-[#8A8478] min-[360px]:inline">
                Đang chờ gửi
              </span>
              {onRemoveQueued && (
                <button
                  type="button"
                  onClick={() => onRemoveQueued(item.id)}
                  aria-label={`Bỏ câu hỏi đang chờ: ${item.text}`}
                  title="Bỏ khỏi hàng đợi"
                  className="flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded-full text-[#8A8478] motion-safe:transition-colors hover:bg-[var(--widget-accent-soft)] hover:text-[var(--widget-accent)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)]"
                >
                  <svg
                    className="h-3 w-3"
                    fill="none"
                    viewBox="0 0 24 24"
                    stroke="currentColor"
                    strokeWidth={2.2}
                    aria-hidden="true"
                  >
                    <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
                  </svg>
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      <form
        onSubmit={handleSubmit}
        className="flex items-center gap-2 border-t border-[#E7E1D5] bg-[#FBF9F4] p-3"
      >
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
            "min-w-0 flex-1 rounded-full border border-[#E1DBCF] bg-white px-4 py-2.5 text-[15px] text-[#23261F] outline-none",
            "placeholder:text-[#7A7469]",
            "motion-safe:transition-[border-color,box-shadow,background-color] motion-safe:duration-200",
            "hover:border-[#CFC8BA] focus:border-[color:var(--widget-accent)] focus:ring-4 focus:ring-[var(--widget-accent-soft)]",
            "disabled:cursor-not-allowed disabled:opacity-50"
          )}
        />

        {isLoading && onInterrupt && (
          <button
            type="button"
            onClick={onInterrupt}
            aria-label={UI_TEXT.STOP}
            title={UI_TEXT.STOP}
            className={cn(
              "flex h-10 w-10 shrink-0 cursor-pointer items-center justify-center rounded-full",
              "border border-[#DDD6C8] bg-[#F3F0E8] text-[#5C5749]",
              "motion-safe:transition-colors motion-safe:duration-200",
              "hover:bg-[#EFECE4] hover:text-[#23261F] active:scale-95",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[color:var(--widget-accent)]"
            )}
          >
            <span aria-hidden="true" className="text-[12px] leading-none">
              ■
            </span>
          </button>
        )}

        <button
          type="submit"
          disabled={isSendDisabled}
          aria-label={UI_TEXT.SEND}
          title={UI_TEXT.SEND}
          className={cn(
            "flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-white",
            "bg-[var(--widget-accent)] shadow-[0_8px_18px_-8px_var(--widget-accent)]",
            "motion-safe:transition-[opacity,transform,box-shadow] motion-safe:duration-200",
            isSendDisabled
              ? "cursor-not-allowed opacity-35 shadow-none"
              : "cursor-pointer hover:opacity-90 hover:shadow-[0_10px_22px_-8px_var(--widget-accent)] active:scale-95"
          )}
        >
          <svg
            className="h-4 w-4"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            strokeWidth={2}
            aria-hidden="true"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              d="M4.5 12h15m0 0l-6-6m6 6l-6 6"
            />
          </svg>
        </button>
      </form>
    </div>
  );
}
