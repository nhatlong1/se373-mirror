"use client";

import React, { useEffect } from "react";
import { HOST_EVENTS } from "@/config/constants";

interface WidgetBlockedCardProps {
  title: string;
  detail: string;
  icon?: string;
}

/**
 * Hiển thị thông báo từ chối nhúng widget (khóa công khai sai hoặc domain ngoài allowlist)
 * và báo cho parent iframe (embed.js) mở rộng khung để người dùng thấy rõ cảnh báo.
 */
export function WidgetBlockedCard({
  title,
  detail,
  icon = "🚫",
}: WidgetBlockedCardProps) {
  useEffect(() => {
    if (window.parent !== window) {
      window.parent.postMessage({ type: HOST_EVENTS.EXPAND }, "*");
    }
  }, []);

  return (
    <main className="w-full h-screen bg-transparent flex items-end justify-end p-4">
      <div className="bg-red-50 dark:bg-zinc-900 border border-red-300 dark:border-red-900 text-red-700 dark:text-red-400 p-4 rounded-2xl shadow-xl max-w-sm text-center text-xs">
        <div className="text-2xl mb-1">{icon}</div>
        <div className="font-bold text-sm mb-1">{title}</div>
        <p className="leading-relaxed">{detail}</p>
      </div>
    </main>
  );
}
