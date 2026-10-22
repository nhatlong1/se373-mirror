"use client";

import React from "react";

interface WidgetLauncherProps {
  onClick: () => void;
}

/**
 * Floating launcher button anchored at bottom-right corner.
 */
export function WidgetLauncher({ onClick }: WidgetLauncherProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="Open AI Helpdesk Chat"
      className="w-14 h-14 rounded-full bg-blue-600 hover:bg-blue-700 text-white shadow-xl flex items-center justify-center transition-transform hover:scale-105 active:scale-95"
    >
      <span className="text-2xl">💬</span>
    </button>
  );
}
