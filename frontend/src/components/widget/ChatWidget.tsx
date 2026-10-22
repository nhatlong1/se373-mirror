"use client";

import React, { useState } from "react";
import { useChat } from "@/hooks/useChat";
import { WidgetLauncher } from "./WidgetLauncher";
import { WidgetWindow } from "./WidgetWindow";

interface ChatWidgetProps {
  workspaceId?: string;
  initialSessionId?: string;
  isEmbeddedInIframe?: boolean;
}

/**
 * Core Chat Widget for tenant website iframe integration.
 */
export function ChatWidget({
  workspaceId,
  initialSessionId,
  isEmbeddedInIframe = true,
}: ChatWidgetProps) {
  const [isOpen, setIsOpen] = useState(true);
  const chatState = useChat({ workspaceId, initialSessionId });

  const handleMinimize = () => {
    setIsOpen(false);
    // Optional postMessage hook to inform tenant parent window
    if (typeof window !== "undefined" && window.parent) {
      window.parent.postMessage({ type: "BIZCARE_WIDGET_MINIMIZE" }, "*");
    }
  };

  const handleOpen = () => {
    setIsOpen(true);
    if (typeof window !== "undefined" && window.parent) {
      window.parent.postMessage({ type: "BIZCARE_WIDGET_EXPAND" }, "*");
    }
  };

  return (
    <div className="w-full h-full flex flex-col justify-end items-end">
      {isOpen ? (
        <WidgetWindow
          chatState={chatState}
          onMinimize={handleMinimize}
        />
      ) : (
        <WidgetLauncher onClick={handleOpen} />
      )}
    </div>
  );
}
