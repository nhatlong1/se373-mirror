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
 * Message bubble distinguishing User, Agent, and System notifications.
 * Features subtle entry animation, modern gradient for user, and clean border contrast for agent.
 */
export function MessageBubble({ message }: MessageBubbleProps) {
  const isUser = message.sender === "user";
  const isSystem = message.sender === "system";

  if (isSystem) {
    return (
      <div className="flex justify-center my-2 transition-all duration-200">
        <span className="max-w-[90%] whitespace-pre-line break-words text-center text-[11px] bg-zinc-100/90 dark:bg-zinc-800/90 text-zinc-600 dark:text-zinc-400 px-3 py-1.5 rounded-xl border border-zinc-200/60 dark:border-zinc-700/60 shadow-xs">
          {message.text}
        </span>
      </div>
    );
  }

  const time = formatMessageTime(message.timestamp);

  return (
    <div
      className={`flex flex-col transition-all duration-200 ${
        isUser ? "items-end" : "items-start"
      }`}
    >
      <div
        className={`max-w-[82%] whitespace-pre-line break-words rounded-2xl px-4 py-2.5 text-sm leading-relaxed ${
          isUser
            ? "bg-gradient-to-tr from-blue-600 to-indigo-600 text-white rounded-br-sm shadow-sm shadow-blue-500/10"
            : "bg-zinc-100 dark:bg-zinc-800 text-zinc-900 dark:text-zinc-100 rounded-bl-sm border border-zinc-200/70 dark:border-zinc-700/60 shadow-sm"
        }`}
      >
        {isUser ? message.text : renderInline(message.text)}
      </div>
      {time && (
        <span className="text-[10px] text-zinc-400 dark:text-zinc-500 mt-1 px-1 select-none font-medium">
          {time}
        </span>
      )}
    </div>
  );
}
