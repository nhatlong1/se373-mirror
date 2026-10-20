"use client";

import React from "react";
import { UI_TEXT } from "@/config/constants";
import { cn } from "@/lib/utils";

interface WidgetLauncherProps {
  onClick: () => void;
  /** Ẩn đi khi khung chat đang mở */
  isHidden?: boolean;
}

/**
 * Floating launcher button anchored at bottom-right corner.
 */
export function WidgetLauncher({ onClick, isHidden = false }: WidgetLauncherProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={UI_TEXT.OPEN_CHAT}
      title={UI_TEXT.OPEN_CHAT}
      className={cn(
        "w-14 h-14 rounded-full bg-blue-600 hover:bg-blue-700 text-white shadow-lg flex items-center justify-center",
        "transition-all duration-200 ease-out motion-reduce:transition-none hover:scale-105 active:scale-95",
        isHidden ? "invisible opacity-0 scale-75" : "visible opacity-100 scale-100"
      )}
    >
      <span className="text-2xl" aria-hidden="true">
        💬
      </span>
    </button>
  );
}
