import React from "react";
import { ChatMessage } from "@/types";
import { formatMessageTime } from "@/utils";

/**
 * LLM hay trả lời bằng markdown nhẹ: hiển thị **đậm**, bỏ dấu `code`, không render HTML.
 */
function renderInline(text: string): React.ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
      <strong key={i}>{part.slice(2, -2)}</strong>
    ) : (
      part.replace(/`([^`]+)`/g, "$1")
    )
  );
}

interface MessageBubbleProps {
  message: ChatMessage;
}

/**
 * Customer messages use a deep ink bubble; agent messages read like a small
 * written note on white paper. System notices stay as a quiet accent line.
 */
export function MessageBubble({ message }: MessageBubbleProps) {
  const isUser = message.sender === "user";
  const isSystem = message.sender === "system";

  if (isSystem) {
    return (
      <div className="my-1 flex justify-center">
        <span className="max-w-[90%] whitespace-pre-line break-words rounded-full bg-[var(--widget-accent-soft)] px-3 py-1.5 text-center text-[10.5px] font-medium leading-relaxed text-[var(--widget-accent)]">
          {message.text}
        </span>
      </div>
    );
  }

  const time = formatMessageTime(message.timestamp);

  return (
    <div className={`flex flex-col ${isUser ? "items-end" : "items-start"}`}>
      <div
        className={`max-w-[84%] whitespace-pre-line break-words px-3.5 py-2.5 text-[13.5px] leading-[1.55] ${
          isUser
            ? "rounded-[18px] rounded-br-[6px] bg-[#23261F] text-[#FBF9F4] shadow-[0_3px_10px_-4px_rgba(35,38,31,0.35)]"
            : "rounded-[18px] rounded-bl-[6px] border border-[#E7E1D5] bg-white text-[#2B2E28] shadow-[0_1px_2px_rgba(35,38,31,0.04)]"
        }`}
      >
        {isUser ? message.text : renderInline(message.text)}
      </div>
      {time && (
        <span className="mt-1 px-1 text-[9.5px] font-medium tabular-nums text-[#6F695F] select-none">
          {time}
        </span>
      )}
    </div>
  );
}