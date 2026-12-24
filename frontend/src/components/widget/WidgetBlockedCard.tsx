"use client";

import React, { useEffect } from "react";
import { HOST_EVENTS } from "@/config/constants";
import { LiveBanner } from "@/components/ui/LiveBanner";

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
    <main className="flex h-screen w-full items-end justify-end bg-transparent p-4">
      <LiveBanner
        tone="error"
        unstyled
        className="max-w-sm rounded-[22px] border border-rose-200 bg-[#FFF9F7] p-4 text-center text-rose-800 shadow-[0_28px_70px_-24px_rgba(35,38,31,0.4)]"
      >
        <div className="mb-1 text-2xl" aria-hidden="true">{icon}</div>
        <div className="mb-1 text-[13px] font-semibold">{title}</div>
        <p className="text-[11px] leading-relaxed">{detail}</p>
      </LiveBanner>
    </main>
  );
}