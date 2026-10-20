import React from "react";
import { ChatMessage } from "@/types";

interface MessageBubbleProps {
  message: ChatMessage;
}

/**
 * Message bubble distinguishing User, Agent, and System notifications.
 */
export function MessageBubble({ message }: MessageBubbleProps) {
  const isUser = message.sender === "user";
  const isSystem = message.sender === "system";

  if (isSystem) {
    return (
      <div className="flex justify-center my-2">
        <span className="text-[11px] bg-zinc-100 dark:bg-zinc-800 text-zinc-500 px-2 py-1 rounded-full">
          {message.text}
        </span>
      </div>
    );
  }

  return (
    <div className={`flex flex-col ${isUser ? "items-end" : "items-start"}`}>
      <div
        className={`max-w-[80%] rounded-2xl px-3.5 py-2 text-sm leading-relaxed ${
          isUser
            ? "bg-blue-600 text-white rounded-br-none"
            : "bg-zinc-100 dark:bg-zinc-800 text-zinc-900 dark:text-zinc-100 rounded-bl-none"
        }`}
      >
        {message.text}
      </div>
      <span className="text-[10px] text-zinc-400 mt-1 px-1">
        {message.timestamp}
      </span>
    </div>
  );
}
