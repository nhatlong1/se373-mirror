"use client";
import { ArrowRight, X } from "lucide-react";

import React, { useEffect, useRef, useState } from "react";
import { iconTargetClasses } from "@/components/ui/Button";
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

const MIN_TEXTAREA_HEIGHT_PX = 42;
const MAX_TEXTAREA_HEIGHT_PX = 120;
const CHAR_COUNTER_THRESHOLD = 1600;

/**
 * Chat input: one auto-growing rounded textarea and a single accent send button.
 * Starts as a single-line pill and expands dynamically as text wraps to new lines.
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
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const hasSentRef = useRef(false);

  // Restore focus to input after reply arrives
  useEffect(() => {
    if (!disabled && hasSentRef.current) {
      inputRef.current?.focus();
    }
  }, [disabled]);

  // Keep single-line pill height initially; grow dynamically only when text wraps
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    if (!text) {
      el.style.height = `${MIN_TEXTAREA_HEIGHT_PX}px`;
      el.style.overflowY = "hidden";
      return;
    }
    el.style.height = `${MIN_TEXTAREA_HEIGHT_PX}px`;
    const nextHeight = Math.max(
      MIN_TEXTAREA_HEIGHT_PX,
      Math.min(el.scrollHeight, MAX_TEXTAREA_HEIGHT_PX)
    );
    el.style.height = `${nextHeight}px`;
    el.style.overflowY = el.scrollHeight > MAX_TEXTAREA_HEIGHT_PX ? "auto" : "hidden";
  }, [text]);

  const submitMessage = () => {
    if (!text.trim() || disabled) return;
    hasSentRef.current = true;
    onSend(text);
    setText("");
  };

  const handleSubmit = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    submitMessage();
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submitMessage();
    }
  };

  const isSendDisabled = disabled || !text.trim();
  const showCharCounter = text.length >= CHAR_COUNTER_THRESHOLD;
  const isAtCharLimit = text.length >= CHAT_CONSTANTS.MAX_MESSAGE_LENGTH;

  return (
    <div className="bg-[var(--w-bg)]">
      {queuedMessages.length > 0 && (
        <div
          className="mx-3 mb-0 flex max-h-24 flex-col gap-1.5 overflow-y-auto rounded-2xl border border-[var(--w-border)] bg-[var(--w-surface-pill)] px-2.5 py-2"
          aria-label="Câu hỏi đang chờ gửi"
        >
          {queuedMessages.map((item, index) => (
            <div
              key={item.id}
              className="flex items-center gap-2 rounded-full border border-[var(--w-border-subtle)] bg-[var(--w-bg)] py-1 pl-2.5 pr-1"
            >
              <span
                aria-hidden="true"
                className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-[var(--widget-accent-soft)] text-[9px] font-bold text-[var(--w-accent-ink)]"
              >
                {index + 1}
              </span>
              <span className="min-w-0 flex-1 truncate text-[12px] text-[var(--w-ink)]">
                {item.text}
              </span>
              <span className="hidden shrink-0 text-[10px] font-medium text-[var(--w-ink-faint)] min-[360px]:inline">
                Đang chờ gửi
              </span>
              {onRemoveQueued && (
                <button
                  type="button"
                  onClick={() => onRemoveQueued(item.id)}
                  aria-label={`Bỏ câu hỏi đang chờ: ${item.text}`}
                  title="Bỏ khỏi hàng đợi"
                  className={iconTargetClasses(
                    "h-6 w-6 shrink-0 cursor-pointer rounded-full text-[var(--w-ink-faint)] motion-safe:transition-colors hover:bg-[var(--widget-accent-soft)] hover:text-[var(--w-accent-ink)] bizcare-widget-focus"
                  )}
                >
                  <X className="h-3 w-3" strokeWidth={2.2} aria-hidden="true" />
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      <form
        onSubmit={handleSubmit}
        className="border-t border-[var(--w-border)] bg-[var(--w-bg)] p-3"
      >
        <div className="flex items-end gap-2">
          <textarea
            ref={inputRef}
            rows={1}
            value={text}
            maxLength={CHAT_CONSTANTS.MAX_MESSAGE_LENGTH}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={UI_TEXT.INPUT_PLACEHOLDER}
            aria-label={UI_TEXT.INPUT_LABEL}
            disabled={disabled}
            style={{ height: `${MIN_TEXTAREA_HEIGHT_PX}px` }}
            className={cn(
              "min-w-0 max-h-[120px] flex-1 resize-none overflow-hidden whitespace-pre-wrap break-words",
              "rounded-[22px] border border-[var(--w-border-input)] bg-[var(--w-surface)] px-4 py-2.5 text-[15px] leading-[1.35] text-[var(--w-ink)] bizcare-widget-focus",
              "placeholder:text-[var(--w-ink-placeholder)]",
              "motion-safe:transition-[border-color,box-shadow,background-color] motion-safe:duration-200",
              "hover:border-[var(--w-border-input-hover)] focus-visible:border-[color:var(--widget-accent)]",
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
                "border border-[var(--w-border-strong)] bg-[var(--w-surface-stop)] text-[var(--w-ink-soft)]",
                "motion-safe:transition-colors motion-safe:duration-200",
                "hover:bg-[var(--w-surface-stop-hover)] hover:text-[var(--w-ink)] active:scale-95",
                "bizcare-widget-focus"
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
            <ArrowRight className="h-4 w-4" strokeWidth={2} aria-hidden="true" />
          </button>
        </div>

        {showCharCounter && (
          <div
            aria-live="polite"
            className={cn(
              "mt-1.5 px-2 text-right text-[11px] font-medium tabular-nums",
              isAtCharLimit ? "text-[var(--w-error-ink)]" : "text-[var(--w-ink-mute)]"
            )}
          >
            {text.length}/{CHAT_CONSTANTS.MAX_MESSAGE_LENGTH}
          </div>
        )}
      </form>
    </div>
  );
}
