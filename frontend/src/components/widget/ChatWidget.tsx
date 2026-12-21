"use client";

import React, { useEffect, useState } from "react";
import { useChat } from "@/hooks/useChat";
import { CHAT_CONSTANTS, HOST_EVENTS } from "@/config/constants";
import {
  DEFAULT_WIDGET_THEME,
  PublicProfileOverride,
} from "@/config/workspaces";
import { cn } from "@/utils";
import { WidgetLauncher } from "./WidgetLauncher";
import { WidgetWindow } from "./WidgetWindow";

interface ChatWidgetProps {
  workspaceId?: string;
  initialSessionId?: string;
  /** Public profile from the backend (portal S6/S7) overriding the built-in one */
  profileOverride?: PublicProfileOverride;
}

/** Báo trạng thái cho trang web đang nhúng widget (chỉ khi widget nằm trong iframe) */
function notifyHost(type: string) {
  if (window.parent === window) return;
  // "*" vì widget không biết trước domain của trang nhúng; tin chỉ có trạng thái đóng/mở, không có dữ liệu nhạy cảm
  window.parent.postMessage({ type }, "*");
}

/**
 * Core Chat Widget for tenant website iframe integration.
 * Widget lấp đầy iframe; kích thước iframe do public/embed.js điều khiển dựa trên các tin postMessage.
 */
export function ChatWidget({ workspaceId, initialSessionId, profileOverride }: ChatWidgetProps) {
  const chatState = useChat({ workspaceId, initialSessionId, profileOverride });
  const { isOpen, isReady, openChat, closeChat } = chatState;
  // Trang cha báo đang mở toàn màn hình (màn hình hẹp) → bỏ lề và bo góc
  const [isFullscreen, setIsFullscreen] = useState(false);
  const theme = chatState.workspace.theme ?? DEFAULT_WIDGET_THEME;
  const widgetTheme = chatState.workspace.widgetTheme ?? "light";
  const themeStyle = {
    "--widget-accent": theme.accent,
    "--widget-accent-soft":
      widgetTheme === "dark"
        ? `color-mix(in srgb, ${theme.accent} 22%, #1E211E)`
        : theme.accentSoft,
  } as React.CSSProperties;

  useEffect(() => {
    const handleMessage = (event: MessageEvent) => {
      if (window.parent === window || event.source !== window.parent) return;
      const data = event.data as { type?: unknown; fullscreen?: unknown } | null;
      if (data?.type === HOST_EVENTS.LAYOUT) {
        setIsFullscreen(data.fullscreen === true);
      }
    };
    window.addEventListener("message", handleMessage);
    return () => window.removeEventListener("message", handleMessage);
  }, []);

  // Báo trang cha ngay khi tải xong và mỗi lần đóng/mở:
  // - mở: báo ngay để iframe to ra trước, rồi khung chat mới hiện dần;
  // - đóng: đợi hiệu ứng thu nhỏ chạy xong mới báo, để iframe không bị co lại giữa chừng.
  useEffect(() => {
    if (!isReady) return;
    if (isOpen) {
      notifyHost(HOST_EVENTS.EXPAND);
      return;
    }
    const timer = window.setTimeout(
      () => notifyHost(HOST_EVENTS.MINIMIZE),
      CHAT_CONSTANTS.WIDGET_ANIMATION_MS
    );
    return () => window.clearTimeout(timer);
  }, [isOpen, isReady]);

  return (
    <div
      className="bizcare-widget relative h-full w-full"
      data-widget-theme={widgetTheme}
      style={themeStyle}
    >
      <div
        className={cn(
          "pointer-events-none absolute inset-0 flex items-end justify-end",
          !isFullscreen && "p-4"
        )}
      >
        <WidgetWindow chatState={chatState} isFullscreen={isFullscreen} onMinimize={closeChat} />
      </div>
      <div
        className={cn(
          "absolute bottom-4 right-4",
          // Khi khung chat mở, lớp bọc launcher nằm đè lên nút Gửi → cho click xuyên qua
          isOpen && "pointer-events-none"
        )}
      >
        <WidgetLauncher onClick={openChat} isHidden={isOpen} />
      </div>
    </div>
  );
}
