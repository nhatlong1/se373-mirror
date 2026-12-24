import React from "react";
import { cn } from "@/utils";

export interface SkipLinkProps {
  href?: string;
  label?: string;
  className?: string;
}

/**
 * Shared skip-to-content link (WCAG 2.2 SC 2.4.1).
 * Visually hidden until keyboard-focused, then revealed in the top-left corner
 * with high-contrast styling.
 */
export function SkipLink({
  href = "#main-content",
  label = "Chuyển đến nội dung chính",
  className,
}: SkipLinkProps) {
  return (
    <a
      href={href}
      className={cn(
        "sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[100]",
        "focus:inline-flex focus:items-center focus:rounded-lg focus:border focus:border-white/25",
        "focus:bg-accent-600 focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-white",
        "focus:shadow-lg focus:outline-none focus:ring-2 focus:ring-accent-600 focus:ring-offset-2 focus:ring-offset-surface",
        className
      )}
    >
      {label}
    </a>
  );
}
